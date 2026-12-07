// SPDX-License-Identifier: GPL-2.0-only
/* One-shot hardware qualification for the pinned HawkEye native DMA ABI. */
#include <crypto/sha2.h>
#include <linux/debugfs.h>
#include <linux/delay.h>
#include <linux/dma-mapping.h>
#include <linux/firmware.h>
#include <linux/hrtimer.h>
#include <linux/iopoll.h>
#include <linux/ktime.h>
#include <linux/math64.h>
#include <linux/module.h>
#include <linux/pci.h>
#include <linux/sched/signal.h>
#include <linux/sizes.h>
#include <linux/slab.h>
#include <linux/vmalloc.h>
#include "hawkeye_payload_abi.h"

#define DRIVER "hawkeye_native_diag"
#define HAWKEYE_BDF "0000:02:00.0"
#define ROOT_BDF "0000:00:01.1"
#define HEND 0x48454e44U
#define HSG1 0x48534731U
#define GUARD 0xa5a5a5a5U
#define SG_N 64
#define SG_SWEEPS 32
#define SG_TRIALS 3
#define SG_BUFFER_SIZE (SZ_64K + SZ_4K)
#define SG_TOTAL_BYTES (96ULL * SZ_1M)
#define SG_TARGET_BPS 6301538462ULL
#define PACED_FPS 32U
#define PACED_GROUP 6U
#define PACED_MAX_SECONDS 600U
#define PACED_FIRMWARE_BYTES 5848950U
#define PACED_DETAIL_FIRMWARE_BYTES 15599062U

enum {
	NATIVE_ID = 0x000, NATIVE_STATUS = 0x008, NATIVE_ADDR = 0x010,
	NATIVE_PATTERN = 0x020, NATIVE_START = 0x028,
	SG_ADDR = 0x100, SG_BYTES = 0x110, SG_DESC = 0x118, SG_MARK = 0x120,
	SG_SEED = 0x130, SG_START = 0x138, SG_STATUS = 0x140,
	SG_ID = 0x148, SG_COMPLETED = 0x150,
	BUSY = BIT(0), DONE = BIT(1), FAILED = BIT(2),
};

static char *bdf;
module_param(bdf, charp, 0444);
MODULE_PARM_DESC(bdf, "Explicit HawkEye farm endpoint, 0000:02:00.0");
static bool scatter;
module_param(scatter, bool, 0444);
MODULE_PARM_DESC(scatter, "Run the three 96 MiB generated-pattern C2H trials after duplex smoke");
static char *fixture_name, *oracle_name;
module_param(fixture_name, charp, 0444);
module_param(oracle_name, charp, 0444);
MODULE_PARM_DESC(fixture_name, "Firmware path for one compressed ProRes picture");
MODULE_PARM_DESC(oracle_name, "Firmware path for the exact AV1 output oracle");
static char *paced_name;
static unsigned int paced_seconds;
static bool paced_duplex, paced_stretch40, paced_high_detail;
module_param(paced_duplex, bool, 0444);
MODULE_PARM_DESC(paced_duplex, "Opt in to the two-slot Bank A paced diagnostic");
module_param(paced_stretch40, bool, 0444);
MODULE_PARM_DESC(paced_stretch40, "Select the fixed 40 fps, 600-second two-slot profile");
module_param(paced_high_detail, bool, 0444);
MODULE_PARM_DESC(paced_high_detail, "Require the pinned high-detail fixture in the 40 fps profile");
module_param(paced_name, charp, 0444);
module_param(paced_seconds, uint, 0444);
MODULE_PARM_DESC(paced_name, "Firmware path for the exact held-out or high-detail six-picture group");
MODULE_PARM_DESC(paced_seconds, "32 fps duration in 3-second increments or 600 for paced_stretch40");
static int result = -ENODEV;
module_param(result, int, 0444);
MODULE_PARM_DESC(result, "Diagnostics status as a negative errno or zero");

struct dma_area {
	__le32 *words;
	dma_addr_t address;
};

struct diagnostic {
	struct pci_dev *pdev;
	void __iomem *bar;
	u16 initial_command;
	struct dma_area marker;
	struct dma_area segments[SG_N];
	struct dma_area payload_input, payload_output;
	size_t payload_input_span, payload_output_span;
	bool quarantined;
};

struct payload_picture {
	u32 sequence_id;
	u32 generation, epoch;
	bool keyframe;
	u64 submitted_ns, fenced_ns;
};

/* Binary formats shared with paced_payload.py. */
struct paced_firmware {
	u8 magic[8];
	__le32 input_bytes[PACED_GROUP];
	__le32 output_bytes[PACED_GROUP];
};

struct paced_header {
	u8 magic[8];
	__le32 pictures;
	__le32 group_pictures;
	__le64 start_ns;
	__le64 drained_ns;
};

struct paced_picture {
	__le32 sequence_id;
	__le32 output_bytes;
	__le64 uploaded_ns;
	__le64 submitted_ns;
	__le64 fenced_ns;
	__le64 host_complete_ns;
} __packed;

static_assert(sizeof(struct paced_firmware) == 56);
static_assert(sizeof(struct paced_header) == 32);
static_assert(sizeof(struct paced_picture) == 40);

struct paced_group {
	struct {
		const u8 *packet, *oracle;
		u32 input_bytes, output_bytes;
	} frames[PACED_GROUP];
	u32 max_input, max_output;
	u32 generation, epoch;
	size_t capture_bytes;
};

static struct dentry *paced_root;
static struct debugfs_blob_wrapper paced_capture;

static void write_address(void __iomem *bar, unsigned int reg, dma_addr_t address)
{
	writel(lower_32_bits(address), bar + reg);
	writel(upper_32_bits(address), bar + reg + 8);
}

static int allocate_area(struct diagnostic *diag, struct dma_area *area, size_t bytes)
{
	area->words = dma_alloc_coherent(&diag->pdev->dev, bytes, &area->address, GFP_KERNEL);
	if (!area->words)
		return -ENOMEM;
	if (!area->address || !IS_ALIGNED(area->address, SZ_4K))
		return -EIO;
	return 0;
}

static void release_area(struct diagnostic *diag, struct dma_area *area, size_t bytes)
{
	if (area->words)
		dma_free_coherent(&diag->pdev->dev, bytes, area->words, area->address);
}

static int check_words(struct diagnostic *diag, struct dma_area *area, unsigned int count,
		       unsigned int payload_count, u32 seed, unsigned int start)
{
	unsigned int index;

	for (index = start; index < count; index++) {
		u32 actual = le32_to_cpu(READ_ONCE(area->words[index]));
		u32 expected = index < payload_count ? seed ^ index : GUARD;

		if (actual != expected) {
			dev_err(&diag->pdev->dev,
				"DMA mismatch offset=%#x expected=%#x actual=%#x\n",
				index * 4, expected, actual);
			return -EILSEQ;
		}
	}
	return 0;
}

static int duplex_smoke(struct diagnostic *diag, bool *fenced)
{
	const u32 expected = 0x51d125aa;
	const unsigned int prefix_words = 16;
	struct dma_area *marker = &diag->marker;
	u32 status;
	int ret;

	memset(marker->words, 0xa5, SZ_4K);
	write_address(diag->bar, NATIVE_ADDR, marker->address + prefix_words * 4);
	writel(expected, diag->bar + NATIVE_PATTERN);
	dma_wmb();
	*fenced = false;
	writel(1, diag->bar + NATIVE_START);
	ret = readl_poll_timeout(diag->bar + NATIVE_STATUS, status,
				 status & (DONE | FAILED), 10, 250000);
	if (ret || status != DONE)
		return ret ?: -EIO;
	/* This state follows a successful FPGA read completion of the posted DWORD. */
	dma_rmb();
	*fenced = true;
	if (le32_to_cpu(READ_ONCE(marker->words[prefix_words])) != expected ||
	    check_words(diag, marker, prefix_words, 0, 0, 0) ||
	    check_words(diag, marker, SZ_4K / 4, 0, 0, prefix_words + 1))
		return -EILSEQ;
	dev_info(&diag->pdev->dev, "HAWKEYE_NATIVE_DUPLEX_SMOKE_PASS bytes_each=4\n");
	return 0;
}

static int verify_scatter(struct diagnostic *diag, u32 seed)
{
	unsigned int index;
	int ret;

	for (index = 0; index < SG_N; index++) {
		unsigned int words = (SZ_64K >> (index & 1)) / 4;
		u32 pattern = seed ^ (index << 24) ^ ((SG_SWEEPS - 1) << 16);

		ret = check_words(diag, &diag->segments[index], SG_BUFFER_SIZE / 4, words,
				  pattern, 0);
		if (ret) {
			dev_err(&diag->pdev->dev, "DMA scatter segment=%u\n", index);
			return ret;
		}
	}
	return check_words(diag, &diag->marker, SZ_4K / 4, 0, 0, 1);
}

static int run_scatter(struct diagnostic *diag, bool *fenced, unsigned int mps)
{
	unsigned int index, trial;
	bool rate_met = true;

	for (index = 0; index < SG_N; index++) {
		write_address(diag->bar, SG_ADDR, diag->segments[index].address);
		writel(SZ_64K >> (index & 1), diag->bar + SG_BYTES);
		writel(index, diag->bar + SG_DESC);
	}
	write_address(diag->bar, SG_MARK, diag->marker.address);
	for (trial = 0; trial < SG_TRIALS; trial++) {
		u32 seed = 0xd3002222 ^ (trial << 16);
		u32 expected_marker = seed ^ 0x5b23a149;
		u64 start, elapsed, bps;
		u32 status, completed;
		int ret;

		for (index = 0; index < SG_N; index++)
			memset(diag->segments[index].words, 0xa5, SG_BUFFER_SIZE);
		memset(diag->marker.words, 0xa5, SZ_4K);
		writel(seed, diag->bar + SG_SEED);
		dma_wmb();
		*fenced = false;
		start = ktime_get_ns();
		writel((SG_SWEEPS << 16) | SG_N | (mps >= 256 ? BIT(8) : 0),
		       diag->bar + SG_START);
		while (le32_to_cpu(READ_ONCE(diag->marker.words[0])) != expected_marker) {
			if (ktime_get_ns() - start > 2ULL * NSEC_PER_SEC)
				return -ETIMEDOUT;
			cpu_relax();
		}
		elapsed = ktime_get_ns() - start;
		dma_rmb();
		status = readl(diag->bar + SG_STATUS);
		completed = readl(diag->bar + SG_COMPLETED);
		if (status != DONE || completed != SG_N * SG_SWEEPS || !elapsed)
			return -EIO;
		/* Marker is posted last in the same PCIe ordering domain. */
		*fenced = true;
		ret = verify_scatter(diag, seed);
		if (ret)
			return ret;
		bps = div64_u64(SG_TOTAL_BYTES * NSEC_PER_SEC, elapsed);
		rate_met &= bps >= SG_TARGET_BPS;
		dev_info(&diag->pdev->dev,
			 "HAWKEYE_NATIVE_SCATTER trial=%u bytes=%llu elapsed_ns=%llu bytes_per_sec=%llu integrity=PASS rate_gate=%s\n",
			 trial + 1, SG_TOTAL_BYTES, elapsed, bps,
			 bps >= SG_TARGET_BPS ? "PASS" : "FAIL");
	}
	return rate_met ? 0 : -ERANGE;
}

enum {
	BAR_MAILBOX_ID = 0x800, BAR_ARGUMENT = 0x808, BAR_COMMAND = 0x810,
	BAR_STATUS = 0x818, BAR_RESULT = 0x820, BAR_ACK = 0x828,
	MBOX_READY = BIT(0), MBOX_REPLY = BIT(1), MBOX_ERROR = BIT(2), MBOX_OVERRUN = BIT(3),
	CSR_ID = 0x00, CSR_GENERATION = 0x01, CSR_PERSONA = 0x02, CSR_EPOCH_A = 0x69,
	CSR_SUBMIT = 0x60, CSR_POP = 0x62, CSR_RELEASE = 0x64, CSR_STATE = 0x68,
	CSR_DESCRIPTOR = 0x20, CSR_COMPLETION = 0x40,
};

static int mailbox_xfer(void __iomem *bar, bool write, unsigned int csr, u32 *word)
{
	u32 status;
	int ret;

	ret = readl_poll_timeout(bar + BAR_STATUS, status, status & MBOX_READY, 25, 2000000);
	if (ret || status & (MBOX_REPLY | MBOX_OVERRUN))
		return ret ?: -EIO;
	if (write)
		writel(*word, bar + BAR_ARGUMENT);
	writel(csr | (write ? BIT(31) : 0), bar + BAR_COMMAND);
	ret = readl_poll_timeout(bar + BAR_STATUS, status, status & MBOX_REPLY, 25, 2000000);
	if (ret || status == U32_MAX)
		return ret ?: -EIO;
	if (!write)
		*word = readl(bar + BAR_RESULT);
	writel(1, bar + BAR_ACK);
	return status & (MBOX_ERROR | MBOX_OVERRUN) ? -EIO : 0;
}

static int mailbox_write(void __iomem *bar, unsigned int csr, u32 word)
{
	return mailbox_xfer(bar, true, csr, &word);
}

static void descriptor_bits(u32 *words, unsigned int bit, unsigned int width, u64 value)
{
	unsigned int i;

	for (i = 0; i < width; i++, bit++) {
		if (value & BIT_ULL(i))
			words[bit / 32] |= BIT(bit % 32);
	}
}

static u64 completion_bits(const u32 *words, unsigned int bit, unsigned int width)
{
	u64 value = 0;
	unsigned int i;

	for (i = 0; i < width; i++, bit++) {
		if (words[bit / 32] & BIT(bit % 32))
			value |= BIT_ULL(i);
	}
	return value;
}

static int submit_codec(void __iomem *bar, u32 length, u32 expected, struct payload_picture *picture)
{
	u32 descriptor[16] = {}, completion[10], value;
	u64 start;
	unsigned int i;
	int ret;

	ret = mailbox_xfer(bar, false, CSR_ID, &value);
	if (ret || value != 0x48534331)
		return ret ?: -ENODEV;
	ret = mailbox_xfer(bar, false, CSR_PERSONA, &value);
	if (ret || value != 1)
		return ret ?: -ENODEV;
	ret = mailbox_xfer(bar, false, CSR_GENERATION, &picture->generation);
	if (ret)
		return ret;
	ret = mailbox_xfer(bar, false, CSR_EPOCH_A, &picture->epoch);
	if (ret)
		return ret;
	/* Stream A, with monotonic sequence IDs and timestamps in 1/32 second. */
	descriptor_bits(descriptor, 1, 1, picture->keyframe);
	descriptor_bits(descriptor, 2, 64, picture->sequence_id);
	descriptor_bits(descriptor, 66, 64, picture->sequence_id);
	descriptor_bits(descriptor, 130, 32, HAWKEYE_PAYLOAD_MAX_C2H);
	descriptor_bits(descriptor, 162, 32, length);
	descriptor_bits(descriptor, 194, 64, 0x00b40000);
	descriptor_bits(descriptor, 322, 32, 10);
	descriptor_bits(descriptor, 386, 32, picture->sequence_id);
	descriptor_bits(descriptor, 418, 32, picture->epoch);
	descriptor_bits(descriptor, 450, 32, picture->generation);
	for (i = 0; i < ARRAY_SIZE(descriptor); i++) {
		ret = mailbox_write(bar, CSR_DESCRIPTOR + i, descriptor[i]);
		if (ret)
			return ret;
	}
	ret = mailbox_write(bar, CSR_SUBMIT, 1);
	if (ret)
		return ret;
	start = picture->submitted_ns = ktime_get_ns();
	do {
		ret = mailbox_xfer(bar, false, CSR_STATE, &value);
		if (ret)
			return ret;
		if (ktime_get_ns() - start > 2ULL * NSEC_PER_SEC)
			return -ETIMEDOUT;
		if (!(value & BIT(4)))
			usleep_range(20, 60);
	} while (!(value & BIT(4)));
	picture->fenced_ns = ktime_get_ns();
	for (i = 0; i < ARRAY_SIZE(completion); i++) {
		ret = mailbox_xfer(bar, false, CSR_COMPLETION + i, &completion[i]);
		if (ret)
			return ret;
	}
	if (completion_bits(completion, 0, 9) != picture->keyframe ||
	    completion_bits(completion, 9, 64) != picture->sequence_id ||
	    completion_bits(completion, 73, 64) != picture->sequence_id ||
	    completion_bits(completion, 137, 32) != expected || completion_bits(completion, 169, 32) != 10 ||
	    completion_bits(completion, 201, 32) != picture->sequence_id ||
	    completion_bits(completion, 233, 32) != picture->epoch ||
	    completion_bits(completion, 265, 32) != picture->generation)
		return -EILSEQ;
	return mailbox_write(bar, CSR_POP, 1);
}

static int payload_status(void __iomem *bar, unsigned int reg, u32 *status)
{
	int ret = readl_poll_timeout(bar + reg, *status, *status & HAWKEYE_PAYLOAD_DONE, 25, 2000000);

	return ret ?: (*status == U32_MAX ? -EIO : 0);
}

static int upload_payload(struct diagnostic *diag, size_t length, bool *fenced)
{
	void __iomem *bar = diag->bar;
	u32 status;
	int ret;

	if (readl(bar + HAWKEYE_PAYLOAD_H2C_STATUS))
		return -EBUSY;
	write_address(bar, HAWKEYE_PAYLOAD_H2C_HOST_LO, diag->payload_input.address);
	writel((u32)diag->payload_input_span, bar + HAWKEYE_PAYLOAD_H2C_SPAN);
	writel((u32)length, bar + HAWKEYE_PAYLOAD_H2C_LENGTH);
	writel(0, bar + HAWKEYE_PAYLOAD_H2C_TARGET);
	dma_wmb();
	*fenced = false;
	writel(1, bar + HAWKEYE_PAYLOAD_H2C_GO);
	ret = payload_status(bar, HAWKEYE_PAYLOAD_H2C_STATUS, &status);
	if (ret || status & HAWKEYE_PAYLOAD_QUARANTINED)
		return ret ?: -EIO;
	*fenced = true;
	if ((status & HAWKEYE_PAYLOAD_ERROR) || readl(bar + HAWKEYE_PAYLOAD_H2C_COMPLETED) != length)
		ret = -EILSEQ;
	writel(1, bar + HAWKEYE_PAYLOAD_H2C_ACK);
	return ret;
}

static int download_payload(struct diagnostic *diag, const u8 *oracle, size_t output_bytes,
			    const struct payload_picture *picture, bool *fenced)
{
	void __iomem *bar = diag->bar;
	const u32 nonce = 0xe3f94081 ^ picture->sequence_id;
	size_t marker_offset = ALIGN(output_bytes, HAWKEYE_PAYLOAD_ALIGN);
	unsigned char *bytes = (unsigned char *)diag->payload_output.words;
	__le32 *marker = (__le32 *)(bytes + marker_offset);
	u32 status, visible;
	int ret;

	if (readl(bar + HAWKEYE_PAYLOAD_C2H_STATUS))
		return -EBUSY;
	memset(bytes, 0xa5, diag->payload_output_span);
	write_address(bar, HAWKEYE_PAYLOAD_C2H_HOST_LO, diag->payload_output.address);
	writel((u32)diag->payload_output_span, bar + HAWKEYE_PAYLOAD_C2H_SPAN);
	writel(nonce, bar + HAWKEYE_PAYLOAD_C2H_MARKER);
	writel(0, bar + HAWKEYE_PAYLOAD_C2H_STREAM);
	writel(picture->generation, bar + HAWKEYE_PAYLOAD_C2H_PERSONA_EPOCH);
	writel(picture->epoch, bar + HAWKEYE_PAYLOAD_C2H_STREAM_EPOCH);
	writel(picture->sequence_id, bar + HAWKEYE_PAYLOAD_C2H_SEQUENCE);
	dma_wmb();
	*fenced = false;
	writel(1, bar + HAWKEYE_PAYLOAD_C2H_GO);
	ret = payload_status(bar, HAWKEYE_PAYLOAD_C2H_STATUS, &status);
	if (ret || status & (HAWKEYE_PAYLOAD_QUARANTINED | HAWKEYE_PAYLOAD_ERROR))
		return ret ?: -EIO;
	if (readl(bar + HAWKEYE_PAYLOAD_C2H_LENGTH) != output_bytes)
		return -EILSEQ;
	ret = read_poll_timeout(READ_ONCE, visible, le32_to_cpu((__le32)visible) == nonce,
				25, 2000000, false, *marker);
	if (ret)
		return ret;
	dma_rmb();
	*fenced = true;
	if (memcmp(bytes, oracle, output_bytes) ||
	    memchr_inv(bytes + output_bytes, 0xa5, marker_offset - output_bytes) ||
	    memchr_inv(bytes + marker_offset + 4, 0xa5, diag->payload_output_span - marker_offset - 4))
		return -EILSEQ;
	writel(1, bar + HAWKEYE_PAYLOAD_C2H_ACK);
	ret = readl_poll_timeout(bar + HAWKEYE_PAYLOAD_C2H_STATUS, status, !status, 25, 2000000);
	return ret ?: mailbox_write(bar, CSR_RELEASE, 1);
}

static int payload_limit(void __iomem *bar, u32 *limit)
{
	if (readl(bar + HAWKEYE_PAYLOAD_H2C_ID) != HAWKEYE_PAYLOAD_H2C_SIGNATURE ||
	    readl(bar + HAWKEYE_PAYLOAD_C2H_ID) != HAWKEYE_PAYLOAD_C2H_SIGNATURE ||
	    readl(bar + BAR_MAILBOX_ID) != 0x48434d31)
		return -ENODEV;
	*limit = readl(bar + HAWKEYE_PAYLOAD_H2C_MAX_LENGTH);
	return !*limit || *limit > SZ_4M ? -ENODEV : 0;
}

static int allocate_payload(struct diagnostic *diag, size_t input_bytes, size_t output_bytes)
{
	int ret;

	diag->payload_input_span = ALIGN(input_bytes, HAWKEYE_PAYLOAD_ALIGN);
	diag->payload_output_span = ALIGN(output_bytes, HAWKEYE_PAYLOAD_ALIGN) + 64;
	ret = allocate_area(diag, &diag->payload_input, diag->payload_input_span);
	if (ret)
		return ret;
	return allocate_area(diag, &diag->payload_output, diag->payload_output_span);
}

static void stage_packet(struct diagnostic *diag, const u8 *packet, size_t length)
{
	memcpy(diag->payload_input.words, packet, length);
	memset((u8 *)diag->payload_input.words + length, 0,
	       diag->payload_input_span - length);
}

static int run_payload(struct diagnostic *diag, bool *fenced)
{
	const struct firmware *fixture = NULL, *oracle = NULL;
	struct device *dev = &diag->pdev->dev;
	struct payload_picture picture = { .keyframe = true };
	u64 start, uploaded, completed, downloaded;
	u32 max_input;
	int ret;

	ret = payload_limit(diag->bar, &max_input);
	if (ret)
		return ret;
	ret = request_firmware_direct(&fixture, fixture_name, dev);
	if (ret)
		return ret;
	ret = request_firmware_direct(&oracle, oracle_name, dev);
	if (ret)
		goto put_assets;
	if (!fixture->size || fixture->size > max_input || !oracle->size ||
	    oracle->size > HAWKEYE_PAYLOAD_MAX_C2H) {
		ret = -EINVAL;
		goto put_assets;
	}
	ret = allocate_payload(diag, fixture->size, oracle->size);
	if (ret)
		goto put_assets;
	stage_packet(diag, fixture->data, fixture->size);
	start = ktime_get_ns();
	ret = upload_payload(diag, fixture->size, fenced);
	uploaded = ktime_get_ns();
	if (ret)
		goto put_assets;
	ret = submit_codec(diag->bar, (u32)fixture->size, (u32)oracle->size, &picture);
	completed = ktime_get_ns();
	if (ret)
		goto put_assets;
	ret = download_payload(diag, oracle->data, oracle->size, &picture, fenced);
	downloaded = ktime_get_ns();
	if (!ret)
		dev_info(dev, "HAWKEYE_CODEC_PAYLOAD_PASS input_bytes=%zu output_bytes=%zu upload_ns=%llu codec_ns=%llu download_ns=%llu\n",
			 fixture->size, oracle->size, uploaded-start, completed-uploaded, downloaded-completed);
put_assets:
	release_firmware(oracle);
	release_firmware(fixture);
	return ret;
}

static int paced_firmware_group(const struct firmware *firmware, u32 input_limit,
				bool high_detail, struct paced_group *group)
{
	static const u8 expected_sha256[SHA256_DIGEST_SIZE] = {
		0xa9, 0x6e, 0x94, 0x9e, 0xcb, 0x90, 0x8f, 0xab,
		0xd5, 0x24, 0x25, 0xcb, 0x6e, 0x71, 0x58, 0x46,
		0xe1, 0xe6, 0x67, 0xcf, 0x0c, 0x16, 0x04, 0xda,
		0x81, 0x78, 0x45, 0x93, 0x85, 0x4f, 0x31, 0x32,
	};
	static const u8 detail_sha256[SHA256_DIGEST_SIZE] = {
		0x51, 0x0e, 0x39, 0x45, 0x76, 0xfc, 0x24, 0x56,
		0xa1, 0x47, 0x06, 0xf8, 0x64, 0xa8, 0x42, 0xfc,
		0x48, 0x69, 0x40, 0x08, 0x2e, 0x92, 0xd3, 0xaf,
		0x55, 0xd5, 0xd2, 0x88, 0x9d, 0xea, 0x55, 0xa9,
	};
	const struct paced_firmware *format = (const void *)firmware->data;
	const u8 *digest = high_detail ? detail_sha256 : expected_sha256;
	const size_t length = high_detail ? PACED_DETAIL_FIRMWARE_BYTES : PACED_FIRMWARE_BYTES;
	size_t offset = sizeof(*format);
	u8 observed_sha256[SHA256_DIGEST_SIZE];
	unsigned int index;

	if (firmware->size != length || memcmp(format->magic, "HWPFX001", sizeof(format->magic)))
		return -EINVAL;
	sha256(firmware->data, firmware->size, observed_sha256);
	if (memcmp(observed_sha256, digest, sizeof(observed_sha256)))
		return -EINVAL;
	for (index = 0; index < PACED_GROUP; index++) {
		u32 input_bytes = le32_to_cpu(format->input_bytes[index]);
		u32 output_bytes = le32_to_cpu(format->output_bytes[index]);

		if (!input_bytes || input_bytes > input_limit ||
		    !output_bytes || output_bytes > HAWKEYE_PAYLOAD_MAX_C2H ||
		    (size_t)input_bytes + output_bytes > firmware->size - offset)
			return -EINVAL;
		group->frames[index].packet = firmware->data + offset;
		group->frames[index].oracle = firmware->data + offset + input_bytes;
		group->frames[index].input_bytes = input_bytes;
		group->frames[index].output_bytes = output_bytes;
		group->max_input = max(group->max_input, input_bytes);
		group->max_output = max(group->max_output, output_bytes);
		group->capture_bytes += sizeof(struct paced_picture) + output_bytes;
		offset += (size_t)input_bytes + output_bytes;
	}
	return offset == firmware->size ? 0 : -EINVAL;
}

static int paced_idle(void __iomem *bar)
{
	const u32 idle = BIT(0) | BIT(8);
	const u32 mask = idle | BIT(2) | BIT(4) | BIT(6);
	u64 deadline = ktime_get_ns() + 2ULL * NSEC_PER_SEC;
	u32 state;
	int ret;

	do {
		ret = mailbox_xfer(bar, false, CSR_STATE, &state);
		if (ret)
			return ret;
		if ((state & mask) == idle &&
		    !readl(bar + HAWKEYE_PAYLOAD_H2C_STATUS) &&
		    !readl(bar + HAWKEYE_PAYLOAD_C2H_STATUS))
			return 0;
		usleep_range(20, 60);
	} while (ktime_get_ns() < deadline);
	return -ETIMEDOUT;
}

static int paced_picture(struct diagnostic *diag, const struct paced_group *group,
			 u32 sequence_id, ktime_t release, struct paced_picture *sample, bool *fenced)
{
	const unsigned int index = sequence_id % PACED_GROUP;
	const u32 input_bytes = group->frames[index].input_bytes;
	const u32 output_bytes = group->frames[index].output_bytes;
	struct payload_picture picture = { .sequence_id = sequence_id, .keyframe = index % 3 == 0 };
	void __iomem *bar = diag->bar;
	u32 status;
	int ret;

	if (ktime_before(ktime_get(), release)) {
		set_current_state(TASK_INTERRUPTIBLE);
		if (schedule_hrtimeout(&release, HRTIMER_MODE_ABS))
			return -EINTR;
	}
	if (signal_pending(current))
		return -EINTR;
	stage_packet(diag, group->frames[index].packet, input_bytes);
	ret = upload_payload(diag, input_bytes, fenced);
	if (ret)
		return ret;
	ret = readl_poll_timeout(bar + HAWKEYE_PAYLOAD_H2C_STATUS, status, !status, 25, 2000000);
	if (ret)
		return ret;
	sample->uploaded_ns = cpu_to_le64(ktime_get_ns());
	ret = submit_codec(bar, input_bytes, output_bytes, &picture);
	if (ret)
		return ret;
	if (picture.generation != group->generation || picture.epoch != group->epoch)
		return -ESTALE;
	sample->submitted_ns = cpu_to_le64(picture.submitted_ns);
	sample->fenced_ns = cpu_to_le64(picture.fenced_ns);
	ret = download_payload(diag, group->frames[index].oracle, output_bytes, &picture, fenced);
	if (ret)
		return ret;
	memcpy(sample + 1, diag->payload_output.words, output_bytes);
	ret = paced_idle(bar);
	if (ret)
		return ret;
	sample->host_complete_ns = cpu_to_le64(ktime_get_ns());
	sample->sequence_id = cpu_to_le32(sequence_id);
	sample->output_bytes = cpu_to_le32(output_bytes);
	return 0;
}

static int run_paced_payload(struct diagnostic *diag, bool *fenced)
{
	const u32 pictures = PACED_FPS * paced_seconds;
	const u64 period = NSEC_PER_SEC / PACED_FPS;
	struct paced_group group = {};
	const struct firmware *firmware;
	struct paced_header *header;
	struct dentry *entry;
	u8 *cursor;
	u32 sequence_id, input_limit;
	u64 start_ns, stop_ns;
	size_t extent;
	int ret;

	ret = payload_limit(diag->bar, &input_limit);
	if (ret)
		return ret;
	ret = request_firmware_direct(&firmware, paced_name, &diag->pdev->dev);
	if (ret)
		return ret;
	ret = paced_firmware_group(firmware, input_limit, false, &group);
	if (ret)
		goto put_firmware;
	extent = sizeof(*header) + group.capture_bytes * (pictures / PACED_GROUP);
	if (extent > SZ_64M) {
		ret = -E2BIG;
		goto put_firmware;
	}
	header = vzalloc(extent);
	if (!header) {
		ret = -ENOMEM;
		goto put_firmware;
	}
	ret = allocate_payload(diag, group.max_input, group.max_output);
	if (ret)
		goto free_trace;
	ret = paced_idle(diag->bar);
	if (ret)
		goto free_trace;
	ret = mailbox_xfer(diag->bar, false, CSR_GENERATION, &group.generation);
	if (ret)
		goto free_trace;
	ret = mailbox_xfer(diag->bar, false, CSR_EPOCH_A, &group.epoch);
	if (ret)
		goto free_trace;
	start_ns = ktime_get_ns() + 50ULL * NSEC_PER_MSEC;
	stop_ns = start_ns + (paced_seconds + 60ULL) * NSEC_PER_SEC;
	cursor = (u8 *)(header + 1);
	for (sequence_id = 0; sequence_id < pictures; sequence_id++) {
		struct paced_picture *sample = (void *)cursor;

		if (ktime_get_ns() >= stop_ns) {
			ret = -ETIME;
			goto free_trace;
		}
		ret = paced_picture(diag, &group, sequence_id, ns_to_ktime(start_ns + sequence_id * period),
				    sample, fenced);
		if (ret)
			goto free_trace;
		cursor += sizeof(*sample) + le32_to_cpu(sample->output_bytes);
	}
	memcpy(header->magic, "HWPTR001", sizeof(header->magic));
	header->pictures = cpu_to_le32(pictures);
	header->group_pictures = cpu_to_le32(PACED_GROUP);
	header->start_ns = cpu_to_le64(start_ns);
	header->drained_ns = cpu_to_le64(ktime_get_ns());
	paced_capture.data = header;
	paced_capture.size = extent;
	entry = debugfs_create_blob("paced_capture.bin", 0400, paced_root, &paced_capture);
	if (IS_ERR_OR_NULL(entry)) {
		paced_capture.data = NULL;
		ret = IS_ERR(entry) ? PTR_ERR(entry) : -ENODEV;
		goto free_trace;
	}
	dev_info(&diag->pdev->dev, "HAWKEYE_NATIVE_PACED_PASS sequence_count=%u capture_bytes=%zu\n",
		 pictures, extent);
	goto put_firmware;

free_trace:
	vfree(header);
put_firmware:
	release_firmware(firmware);
	return ret;
}

#include "hawkeye_paced_two_slot_linux.h"

static void clear_addresses(struct diagnostic *diag)
{
	unsigned int index;

	write_address(diag->bar, NATIVE_ADDR, 0);
	if (scatter) {
		write_address(diag->bar, SG_ADDR, 0);
		writel(0, diag->bar + SG_BYTES);
		for (index = 0; index < SG_N; index++)
			writel(index, diag->bar + SG_DESC);
		write_address(diag->bar, SG_MARK, 0);
	}
	readl(diag->bar + NATIVE_ID);
}

static int restore_command(struct pci_dev *pdev, u16 initial)
{
	u16 command;

	pci_disable_device(pdev);
	if (pci_read_config_word(pdev, PCI_COMMAND, &command) || command == U16_MAX)
		return -EIO;
	if (command != initial && (command ^ initial) != PCI_COMMAND_MEMORY)
		return -EIO;
	if (command != initial && pci_write_config_word(pdev, PCI_COMMAND, initial))
		return -EIO;
	if (pci_read_config_word(pdev, PCI_COMMAND, &command) || command != initial)
		return -EIO;
	return 0;
}

static int native_probe(struct pci_dev *pdev, const struct pci_device_id *id)
{
	struct pci_dev *root = pci_upstream_bridge(pdev);
	unsigned int index, mps;
	struct diagnostic *diag;
	bool fenced = true;
	u16 link, command;
	int ret;

	if (strcmp(pci_name(pdev), bdf) || !root || strcmp(pci_name(root), ROOT_BDF) ||
	    root->vendor != 0x8086 || root->device != 0x1905)
		return -ENODEV;
	if (!pci_resource_start(pdev, 0) || pci_resource_len(pdev, 0) != SZ_4K ||
	    !(pci_resource_flags(pdev, 0) & IORESOURCE_MEM) ||
	    pcie_capability_read_word(pdev, PCI_EXP_LNKSTA, &link) ||
	    (link & PCI_EXP_LNKSTA_CLS) != PCI_EXP_LNKSTA_CLS_8_0GB ||
	    (link & PCI_EXP_LNKSTA_NLW) != PCI_EXP_LNKSTA_NLW_X8)
		return -ENODEV;
	if (pci_read_config_word(pdev, PCI_COMMAND, &command) || command == U16_MAX ||
	    command & (PCI_COMMAND_IO | PCI_COMMAND_MEMORY | PCI_COMMAND_MASTER))
		return -EBUSY;

	diag = kzalloc(sizeof(*diag), GFP_KERNEL);
	if (!diag)
		return -ENOMEM;
	diag->pdev = pdev;
	diag->initial_command = command;
	ret = pci_enable_device_mem(pdev);
	if (ret)
		goto free_diag;
	ret = pci_request_region(pdev, 0, DRIVER);
	if (ret)
		goto disable;
	diag->bar = pci_iomap(pdev, 0, SZ_4K);
	if (!diag->bar) {
		ret = -ENOMEM;
		goto release_bar;
	}
	mps = pcie_get_mps(pdev);
	if (mps < 128 || readl(diag->bar + NATIVE_ID) != HEND ||
	    readl(diag->bar + NATIVE_STATUS) & (BUSY | FAILED) ||
	    (scatter && (readl(diag->bar + SG_ID) != HSG1 ||
			 readl(diag->bar + SG_STATUS) & (BUSY | FAILED)))) {
		ret = -ENODEV;
		goto unmap;
	}
	ret = dma_set_mask_and_coherent(&pdev->dev, DMA_BIT_MASK(64));
	if (ret)
		goto unmap;
	if (!fixture_name && !paced_name) {
		ret = allocate_area(diag, &diag->marker, SZ_4K);
		if (ret)
			goto free_dma;
		for (index = 0; scatter && index < SG_N; index++) {
			ret = allocate_area(diag, &diag->segments[index], SG_BUFFER_SIZE);
			if (ret)
				goto free_dma;
		}
	}
	pci_set_master(pdev);
	if (pci_read_config_word(pdev, PCI_COMMAND, &command) || command == U16_MAX ||
	    (command & (PCI_COMMAND_IO | PCI_COMMAND_MEMORY | PCI_COMMAND_MASTER)) !=
	    (PCI_COMMAND_MEMORY | PCI_COMMAND_MASTER)) {
		ret = -EIO;
		goto stop;
	}
	usleep_range(1000, 1500);
	dev_info(&pdev->dev, "HAWKEYE_NATIVE_BEGIN gen=3 lanes=8 mps=%u mrrs=%u scatter=%d\n",
		 mps, pcie_get_readrq(pdev), scatter);
	if (paced_name) {
		ret = paced_duplex ? run_paced_duplex(diag, &fenced) :
			run_paced_payload(diag, &fenced);
	} else if (fixture_name) {
		ret = run_payload(diag, &fenced);
	} else {
		ret = duplex_smoke(diag, &fenced);
		if (!ret && scatter)
			ret = run_scatter(diag, &fenced, mps);
	}
stop:
	pci_clear_master(pdev);
	if (!fenced) {
		/* An unobserved fence leaves in-flight DMA possible. Retain all buffers. */
		diag->quarantined = true;
		pci_dev_get(pdev);
		__module_get(THIS_MODULE);
		pci_set_drvdata(pdev, diag);
		result = ret;
		dev_err(&pdev->dev,
			"HAWKEYE_NATIVE_QUARANTINE rc=%d status=%#x sg_status=%#x h2c=%#x c2h=%#x; retained DMA buffers\n",
			result, readl(diag->bar + NATIVE_STATUS), readl(diag->bar + SG_STATUS),
			readl(diag->bar + HAWKEYE_PAYLOAD_H2C_STATUS), readl(diag->bar + HAWKEYE_PAYLOAD_C2H_STATUS));
		return 0;
	}
	if (!fixture_name && !paced_name)
		clear_addresses(diag);
free_dma:
	for (index = 0; scatter && index < SG_N; index++)
		release_area(diag, &diag->segments[index], SG_BUFFER_SIZE);
	release_area(diag, &diag->marker, SZ_4K);
	release_area(diag, &diag->payload_input, diag->payload_input_span);
	release_area(diag, &diag->payload_output, diag->payload_output_span);
unmap:
	pci_iounmap(pdev, diag->bar);
release_bar:
	pci_release_region(pdev, 0);
disable:
	if (restore_command(pdev, diag->initial_command))
		ret = -EIO;
free_diag:
	kfree(diag);
	result = ret;
	dev_info(&pdev->dev, "HAWKEYE_NATIVE_FINISH result=%d quarantined=0\n", result);
	return 0;
}

static void native_remove(struct pci_dev *pdev)
{
	struct diagnostic *diag = pci_get_drvdata(pdev);

	if (diag && diag->quarantined)
		pci_clear_master(pdev);
}

static const struct pci_device_id native_ids[] = {
	{ PCI_DEVICE(0x1172, 0xa149) },
	{ }
};

static struct pci_driver native_driver = {
	.name = DRIVER,
	.id_table = native_ids,
	.probe = native_probe,
	.remove = native_remove,
	.driver = { .probe_type = PROBE_FORCE_SYNCHRONOUS, .suppress_bind_attrs = true },
};

static int __init native_init(void)
{
	int ret;

	if (!bdf || strcmp(bdf, HAWKEYE_BDF) || (!!fixture_name != !!oracle_name) ||
	    (scatter && (fixture_name || paced_name)) || (fixture_name && paced_name) ||
	    (paced_duplex && !paced_name) || (!!paced_name != !!paced_seconds) ||
	    paced_seconds > PACED_MAX_SECONDS || paced_seconds % 3 ||
	    (paced_stretch40 && (!paced_duplex || paced_seconds != PACED_MAX_SECONDS)) ||
	    (paced_high_detail && !paced_stretch40))
		return -EINVAL;
	if (paced_name) {
		paced_root = debugfs_create_dir(DRIVER, NULL);
		if (IS_ERR_OR_NULL(paced_root))
			return IS_ERR(paced_root) ? PTR_ERR(paced_root) : -ENODEV;
	}
	ret = pci_register_driver(&native_driver);
	if (ret)
		debugfs_remove_recursive(paced_root);
	return ret;
}

static void __exit native_exit(void)
{
	pci_unregister_driver(&native_driver);
	debugfs_remove_recursive(paced_root);
	vfree(paced_capture.data);
}

module_init(native_init);
module_exit(native_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("One-shot bounded HawkEye native PCIe DMA diagnostics");
