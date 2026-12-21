/* SPDX-License-Identifier: GPL-2.0-only */
/* Included by the isolated diagnostic overlay after the one-slot helpers. */
#include "hawkeye_paced_two_slot.c"

#define DUPLEX_SLOT_CAPS 0x48530102U
#define DUPLEX_CSR_CAPS 0x6b
#define DUPLEX_CSR_RELEASE_TAG 0x78
#define DUPLEX_SLOT_STRIDE 0x00400000U
#define DUPLEX_OUTPUT_BASE 0x01000000U
#define DUPLEX_OUTPUT_STRIDE 0x00500000U
#define DUPLEX_FRAME_READY BIT(0)
#define DUPLEX_COMMAND_VALID BIT(2)
#define DUPLEX_COMPLETION_VALID BIT(4)
#define DUPLEX_OUTPUT_LEASE BIT(6)
#define DUPLEX_INPUT_FREE (BIT(12) | BIT(13))

struct duplex_linux {
	struct diagnostic *diag;
	u8 *cursor, *end, *first_group, *capture_end;
	bool upload_pending, upload_acked, download_pending, staged;
	u32 staged_sequence;
};

static u64 duplex_now(void *opaque)
{
	return ktime_get_ns();
}

static int duplex_epoch(struct duplex_linux *context, const struct hk_tag *tag)
{
	void __iomem *bar = context->diag->bar;
	u32 generation, epoch;
	int ret;

	ret = mailbox_xfer(bar, false, CSR_GENERATION, &generation);
	if (ret)
		return ret;
	ret = mailbox_xfer(bar, false, CSR_EPOCH_A, &epoch);
	if (ret)
		return ret;
	return generation == tag->persona_epoch && epoch == tag->stream_epoch ? 0 : -ESTALE;
}

static int duplex_upload_start(void *opaque, const struct hk_job *job)
{
	struct duplex_linux *context = opaque;
	struct diagnostic *diag = context->diag;
	void __iomem *bar = diag->bar;
	const u32 slot = job->tag.sequence & 1U;
	u32 state;
	int ret;

	if (context->upload_pending || context->upload_acked)
		return -EIO;
	ret = duplex_epoch(context, &job->tag);
	if (ret)
		return ret;
	ret = mailbox_xfer(bar, false, CSR_STATE, &state);
	if (ret)
		return ret;
	if (!(state & BIT(12 + slot)))
		return 1;
	state = readl(bar + HAWKEYE_PAYLOAD_H2C_STATUS);
	if (state)
		return -EIO;
	stage_packet(diag, job->fixture->input, job->fixture->input_bytes);
	write_address(bar, HAWKEYE_PAYLOAD_H2C_HOST_LO, diag->payload_input.address);
	writel((u32)diag->payload_input_span, bar + HAWKEYE_PAYLOAD_H2C_SPAN);
	writel(job->fixture->input_bytes, bar + HAWKEYE_PAYLOAD_H2C_LENGTH);
	writel(slot << 1, bar + HAWKEYE_PAYLOAD_H2C_TARGET);
	dma_wmb();
	context->upload_pending = true;
	writel(1, bar + HAWKEYE_PAYLOAD_H2C_GO);
	return 0;
}

static int duplex_upload_poll(void *opaque, const struct hk_job *job)
{
	struct duplex_linux *context = opaque;
	void __iomem *bar = context->diag->bar;
	u32 status = readl(bar + HAWKEYE_PAYLOAD_H2C_STATUS);

	if (status == U32_MAX || status & HAWKEYE_PAYLOAD_QUARANTINED)
		return -EIO;
	if (context->upload_acked) {
		if (status)
			return 1;
		context->upload_acked = false;
		return 0;
	}
	if (!(status & HAWKEYE_PAYLOAD_DONE))
		return 1;
	context->upload_pending = false;
	if (status & HAWKEYE_PAYLOAD_ERROR ||
	    readl(bar + HAWKEYE_PAYLOAD_H2C_COMPLETED) != job->fixture->input_bytes)
		return -EILSEQ;
	writel(1, bar + HAWKEYE_PAYLOAD_H2C_ACK);
	context->upload_acked = true;
	return 1;
}

static int duplex_submit(void *opaque, const struct hk_job *job)
{
	struct duplex_linux *context = opaque;
	void __iomem *bar = context->diag->bar;
	const u32 slot = job->tag.sequence & 1U;
	u32 descriptor[16] = {}, state;
	unsigned int word;
	int ret;

	ret = duplex_epoch(context, &job->tag);
	if (ret)
		return ret;
	if (!context->staged) {
		ret = mailbox_xfer(bar, false, CSR_STATE, &state);
		if (ret)
			return ret;
		if (state & DUPLEX_COMMAND_VALID)
			return 1;
		descriptor_bits(descriptor, 1, 1, job->fixture->keyframe);
		descriptor_bits(descriptor, 2, 64, job->tag.sequence);
		descriptor_bits(descriptor, 66, 64, job->tag.sequence);
		descriptor_bits(descriptor, 130, 32, HK_MAX_OUTPUT);
		descriptor_bits(descriptor, 162, 32, job->fixture->input_bytes);
		descriptor_bits(descriptor, 194, 64, DUPLEX_OUTPUT_BASE + slot * DUPLEX_OUTPUT_STRIDE);
		descriptor_bits(descriptor, 258, 64, slot * DUPLEX_SLOT_STRIDE);
		descriptor_bits(descriptor, 322, 32, 10 + slot);
		descriptor_bits(descriptor, 354, 32, slot);
		descriptor_bits(descriptor, 386, 32, job->tag.sequence);
		descriptor_bits(descriptor, 418, 32, job->tag.stream_epoch);
		descriptor_bits(descriptor, 450, 32, job->tag.persona_epoch);
		for (word = 0; word < ARRAY_SIZE(descriptor); word++) {
			ret = mailbox_write(bar, CSR_DESCRIPTOR + word, descriptor[word]);
			if (ret)
				return ret;
		}
		context->staged = true;
		context->staged_sequence = job->tag.sequence;
	}
	if (context->staged_sequence != job->tag.sequence)
		return -ESTALE;
	ret = mailbox_xfer(bar, false, CSR_STATE, &state);
	if (ret)
		return ret;
	if (!(state & DUPLEX_FRAME_READY))
		return 1;
	ret = mailbox_write(bar, CSR_SUBMIT, 1);
	if (!ret)
		context->staged = false;
	return ret;
}

static int duplex_peek_completion(void *opaque, struct hk_completion *completion)
{
	struct duplex_linux *context = opaque;
	void __iomem *bar = context->diag->bar;
	u32 words[10], state;
	unsigned int word;
	int ret;

	ret = mailbox_xfer(bar, false, CSR_STATE, &state);
	if (ret)
		return ret;
	if (!(state & DUPLEX_COMPLETION_VALID))
		return 1;
	for (word = 0; word < ARRAY_SIZE(words); word++) {
		ret = mailbox_xfer(bar, false, CSR_COMPLETION + word, &words[word]);
		if (ret)
			return ret;
	}
	completion->keyframe = completion_bits(words, 0, 1);
	completion->status = completion_bits(words, 1, 8);
	completion->dts = completion_bits(words, 9, 64);
	completion->pts = completion_bits(words, 73, 64);
	completion->length = completion_bits(words, 137, 32);
	completion->output_buffer = completion_bits(words, 169, 32);
	completion->tag.sequence = completion_bits(words, 201, 32);
	completion->tag.stream_epoch = completion_bits(words, 233, 32);
	completion->tag.persona_epoch = completion_bits(words, 265, 32);
	return 0;
}

static u32 duplex_nonce(const struct hk_job *job)
{
	return 0xf0c91b71U ^ job->tag.sequence;
}

static int duplex_fetch_start(void *opaque, const struct hk_job *job)
{
	struct duplex_linux *context = opaque;
	struct diagnostic *diag = context->diag;
	void __iomem *bar = diag->bar;
	u32 state;
	int ret;

	if (context->download_pending || readl(bar + HAWKEYE_PAYLOAD_C2H_STATUS))
		return -EIO;
	ret = duplex_epoch(context, &job->tag);
	if (ret)
		return ret;
	ret = mailbox_xfer(bar, false, CSR_STATE, &state);
	if (ret)
		return ret;
	if (state & DUPLEX_OUTPUT_LEASE)
		return 1;
	if (!(state & DUPLEX_COMPLETION_VALID))
		return -ESTALE;
	ret = mailbox_write(bar, CSR_POP, 1);
	if (ret)
		return ret;
	ret = mailbox_xfer(bar, false, CSR_STATE, &state);
	if (ret || !(state & DUPLEX_OUTPUT_LEASE))
		return ret ?: -ESTALE;
	memset(diag->payload_output.words, 0xa5, diag->payload_output_span);
	write_address(bar, HAWKEYE_PAYLOAD_C2H_HOST_LO, diag->payload_output.address + 32);
	writel((u32)diag->payload_output_span - 32, bar + HAWKEYE_PAYLOAD_C2H_SPAN);
	writel(duplex_nonce(job), bar + HAWKEYE_PAYLOAD_C2H_MARKER);
	writel(0, bar + HAWKEYE_PAYLOAD_C2H_STREAM);
	writel(job->tag.persona_epoch, bar + HAWKEYE_PAYLOAD_C2H_PERSONA_EPOCH);
	writel(job->tag.stream_epoch, bar + HAWKEYE_PAYLOAD_C2H_STREAM_EPOCH);
	writel(job->tag.sequence, bar + HAWKEYE_PAYLOAD_C2H_SEQUENCE);
	dma_wmb();
	context->download_pending = true;
	writel(1, bar + HAWKEYE_PAYLOAD_C2H_GO);
	return 0;
}

static int duplex_fetch_poll(void *opaque, const struct hk_job *job, struct hk_capture *capture)
{
	struct duplex_linux *context = opaque;
	struct diagnostic *diag = context->diag;
	void __iomem *bar = diag->bar;
	size_t length = job->fixture->output_bytes;
	size_t offset = ALIGN(length, HAWKEYE_PAYLOAD_ALIGN);
	u8 *bytes = (u8 *)diag->payload_output.words + 32;
	const __le32 *marker = (const __le32 *)(bytes + offset);
	u32 status = readl(bar + HAWKEYE_PAYLOAD_C2H_STATUS);

	if (status == U32_MAX || status & (HAWKEYE_PAYLOAD_QUARANTINED | HAWKEYE_PAYLOAD_ERROR))
		return -EIO;
	if (!(status & HAWKEYE_PAYLOAD_DONE))
		return 1;
	if (readl(bar + HAWKEYE_PAYLOAD_C2H_LENGTH) != length)
		return -EILSEQ;
	if (le32_to_cpu(READ_ONCE(*marker)) != duplex_nonce(job))
		return 1;
	dma_rmb();
	/* Transport accepts only the matching popped full tag. The ordered
	 * marker is derived from that operation's absolute sequence.
	 */
	capture->tag = job->tag;
	capture->length = length;
	capture->bytes = bytes;
	capture->ordered_marker = true;
	capture->guards_intact = !memchr_inv(bytes - 32, 0xa5, 32) &&
				!memchr_inv(bytes + length, 0xa5, offset - length) &&
				!memchr_inv(bytes + offset + 4, 0xa5, diag->payload_output_span - offset - 36);
	return 0;
}

static int duplex_release_capture(void *opaque, const struct hk_job *job)
{
	struct duplex_linux *context = opaque;
	void __iomem *bar = context->diag->bar;
	u32 status;
	int ret;

	ret = duplex_epoch(context, &job->tag);
	if (ret)
		return ret;
	writel(1, bar + HAWKEYE_PAYLOAD_C2H_ACK);
	ret = readl_poll_timeout(bar + HAWKEYE_PAYLOAD_C2H_STATUS, status, !status, 25, 2000000);
	if (ret)
		return ret;
	ret = mailbox_write(bar, DUPLEX_CSR_RELEASE_TAG, job->tag.sequence);
	if (ret)
		return ret;
	ret = mailbox_write(bar, DUPLEX_CSR_RELEASE_TAG + 1, job->tag.stream_epoch);
	if (ret)
		return ret;
	ret = mailbox_write(bar, DUPLEX_CSR_RELEASE_TAG + 2, job->tag.persona_epoch);
	if (ret)
		return ret;
	ret = mailbox_write(bar, CSR_RELEASE, 1);
	if (!ret)
		context->download_pending = false;
	return ret;
}

struct pcm_journal_header {
	u8 magic[8];
	__le32 fps, pictures, group_pictures, persona, generation;
	__le64 start_ns, drained_ns;
	__le32 epoch, outstanding;
	u8 manifest_sha256[32];
} __packed;

struct pcm_journal_row {
	__le32 sequence_id, fixture_index, generation, epoch, output_bytes;
	__le64 release_ns, uploaded_ns, submitted_ns, fenced_ns, host_complete_ns;
	u8 oracle_sha256[32];
} __packed;

static_assert(sizeof(struct pcm_journal_header) == 84);
static_assert(sizeof(struct pcm_journal_row) == 92);
static const u8 pcm_manifest_sha256[32] = { 0xbd, 0x29, 0xa2, 0x3e, 0x95, 0x7b, 0xab, 0xa8, 0x2c, 0x0c, 0xcb, 0x2a, 0x8d, 0x9c, 0x4b, 0x1f, 0x5f, 0xbd, 0x40, 0x85, 0x19, 0x3f, 0x1f, 0x1b, 0x48, 0x12, 0xdd, 0x4d, 0x9c, 0x41, 0x5d, 0x88 };
static const u8 pcm_oracle_sha256[HK_GROUP][32] = {
	{ 0xaf, 0x35, 0x9a, 0xc8, 0x78, 0x7b, 0x7d, 0x85, 0x5e, 0x40, 0xcb, 0x76, 0x52, 0xf1, 0x11, 0x53, 0xf1, 0x21, 0xf3, 0xc1, 0x71, 0x54, 0xe4, 0x08, 0x28, 0xd6, 0x0b, 0x89, 0xa2, 0xc2, 0xd5, 0x86 },
	{ 0xcb, 0x50, 0xb8, 0x8c, 0x52, 0xec, 0x31, 0x6f, 0xc1, 0x2b, 0xd3, 0xe4, 0x85, 0xc8, 0x2d, 0xb0, 0x07, 0x41, 0x64, 0x19, 0xfd, 0xa3, 0x7b, 0xa2, 0xee, 0x34, 0x7f, 0xe5, 0xd2, 0x21, 0x90, 0x81 },
	{ 0xde, 0x66, 0x6b, 0x98, 0x8f, 0x52, 0xed, 0xe8, 0x38, 0x1e, 0xe7, 0xdc, 0x43, 0x98, 0xf5, 0x7e, 0x02, 0x20, 0xb0, 0x3e, 0xd9, 0x66, 0x87, 0xb9, 0x98, 0xc8, 0x5e, 0xb0, 0x35, 0x05, 0xc2, 0x81 },
	{ 0xc7, 0x94, 0xc7, 0x50, 0xeb, 0x27, 0x9a, 0xe0, 0xf8, 0x18, 0xd1, 0xb2, 0xb1, 0x79, 0xd2, 0xb8, 0xb7, 0xc7, 0xa2, 0x02, 0x4a, 0x58, 0x74, 0xda, 0xce, 0x68, 0x91, 0xfa, 0x94, 0x1d, 0x70, 0xe2 },
	{ 0x9d, 0x68, 0xad, 0x48, 0x7e, 0xae, 0x59, 0xe8, 0x9b, 0xdf, 0x24, 0x50, 0x99, 0xe5, 0x4d, 0x34, 0x35, 0x1b, 0x38, 0xfb, 0x25, 0x9b, 0x05, 0x28, 0xcc, 0x55, 0xd6, 0x6d, 0x93, 0x44, 0xb6, 0xc6 },
	{ 0xbc, 0xe0, 0x7f, 0xa5, 0x94, 0x42, 0xbb, 0x0c, 0xb0, 0xe2, 0xe8, 0xa0, 0xa9, 0x91, 0x85, 0x06, 0xa9, 0xe5, 0x4b, 0x58, 0x65, 0x9e, 0x23, 0x79, 0x5a, 0x71, 0xbb, 0x56, 0x75, 0x06, 0xb8, 0xb9 },
	{ 0x0e, 0x4d, 0x30, 0x73, 0x00, 0xe3, 0x6a, 0xf1, 0xe8, 0xbb, 0xb0, 0x62, 0xbf, 0x29, 0xb1, 0x97, 0x02, 0x87, 0xac, 0x20, 0x5b, 0x08, 0x90, 0x07, 0xad, 0x2d, 0x37, 0xd5, 0x26, 0x22, 0x47, 0x9c },
	{ 0x80, 0x45, 0xa4, 0x22, 0xd0, 0x62, 0x6d, 0x14, 0x09, 0xc4, 0x5a, 0xf9, 0xb5, 0x70, 0xa8, 0xe2, 0xaa, 0x38, 0x07, 0x08, 0xd4, 0x9d, 0xdc, 0x56, 0xe4, 0x24, 0x5c, 0x0d, 0x0b, 0x70, 0xa9, 0xdc },
	{ 0xaf, 0xb8, 0x41, 0x72, 0xba, 0xa2, 0x07, 0x0e, 0xd2, 0x49, 0xb9, 0x25, 0x3c, 0x37, 0x69, 0x21, 0x03, 0xf7, 0x82, 0xd4, 0xe1, 0xed, 0x4c, 0xb6, 0x65, 0x13, 0x26, 0xaa, 0x48, 0xc0, 0x2e, 0x8b },
	{ 0x89, 0x63, 0x62, 0x82, 0x37, 0x55, 0x3d, 0x56, 0xb9, 0x3a, 0xbb, 0x6f, 0x6b, 0xfb, 0xdb, 0xc1, 0x17, 0x79, 0x2f, 0x11, 0xfe, 0x5d, 0x6f, 0x25, 0x40, 0x67, 0xce, 0x57, 0x2d, 0xaa, 0x88, 0x36 },
	{ 0x89, 0x9e, 0x96, 0x2d, 0x52, 0x9d, 0xe1, 0x1b, 0x9e, 0x4a, 0xdf, 0x07, 0xd0, 0x17, 0xf5, 0x98, 0xd6, 0x35, 0x0f, 0x4c, 0x2b, 0xa2, 0x19, 0x32, 0xd9, 0x95, 0xf9, 0xd4, 0x95, 0xc1, 0xb1, 0xf8 },
	{ 0xd8, 0x7f, 0xeb, 0xd6, 0x79, 0x38, 0xa6, 0x8c, 0x1f, 0x37, 0x17, 0x52, 0x57, 0xb9, 0x15, 0x99, 0xce, 0x4f, 0x2e, 0x4c, 0xdb, 0xd4, 0x33, 0x98, 0xdc, 0x77, 0x45, 0x25, 0x70, 0x0c, 0x6c, 0x93 },
};

static int duplex_record(void *opaque, const struct hk_job *job, const hk_u8 *bytes)
{
	struct duplex_linux *context = opaque;
	struct pcm_journal_row *sample = (void *)context->cursor;
	const u32 sequence = job->tag.sequence, index = sequence % HK_GROUP;
	const u32 length = job->fixture->output_bytes;

	if (context->end - context->cursor < sizeof(*sample))
		return -ENOSPC;
	if (sequence < HK_GROUP) {
		if (context->capture_end - context->first_group < length)
			return -ENOSPC;
		memcpy(context->first_group, bytes, length);
		context->first_group += length;
	}
	sample->sequence_id = cpu_to_le32(sequence);
	sample->fixture_index = cpu_to_le32(index);
	sample->generation = cpu_to_le32(job->tag.persona_epoch);
	sample->epoch = cpu_to_le32(job->tag.stream_epoch);
	sample->output_bytes = cpu_to_le32(length);
	sample->release_ns = cpu_to_le64(job->release_ns);
	sample->uploaded_ns = cpu_to_le64(job->uploaded_ns);
	sample->submitted_ns = cpu_to_le64(job->submitted_ns);
	sample->fenced_ns = cpu_to_le64(job->fenced_ns);
	sample->host_complete_ns = cpu_to_le64(job->host_complete_ns);
	/* hk_scheduler_step compared the entire observed packet before ACK. */
	memcpy(sample->oracle_sha256, pcm_oracle_sha256[index], sizeof(sample->oracle_sha256));
	context->cursor += sizeof(*sample);
	return 0;
}

static int duplex_drained(void *opaque)
{
	struct duplex_linux *context = opaque;
	void __iomem *bar = context->diag->bar;
	u32 status;
	int ret;

	ret = mailbox_xfer(bar, false, CSR_STATE, &status);
	if (ret)
		return ret;
	if ((status & DUPLEX_INPUT_FREE) != DUPLEX_INPUT_FREE ||
	    status & (DUPLEX_COMMAND_VALID | DUPLEX_COMPLETION_VALID | DUPLEX_OUTPUT_LEASE))
		return 1;
	if (readl(bar + HAWKEYE_PAYLOAD_H2C_STATUS) || readl(bar + HAWKEYE_PAYLOAD_C2H_STATUS))
		return 1;
	return 0;
}

static const struct hk_ops duplex_ops = {
	.now_ns = duplex_now,
	.upload_start = duplex_upload_start,
	.upload_poll = duplex_upload_poll,
	.submit = duplex_submit,
	.peek_completion = duplex_peek_completion,
	.fetch_start = duplex_fetch_start,
	.fetch_poll = duplex_fetch_poll,
	.release_capture = duplex_release_capture,
	.record = duplex_record,
	.is_drained = duplex_drained,
};

static int duplex_profile_ready(void __iomem *bar)
{
	u32 value, max_input;
	int ret;

	ret = payload_limit(bar, &max_input);
	if (ret || max_input != HK_MAX_INPUT || readl(bar + HAWKEYE_PAYLOAD_C2H_CAPS) != 2)
		return ret ?: -ENODEV;
	ret = mailbox_xfer(bar, false, CSR_ID, &value);
	if (ret || value != 0x48534331)
		return ret ?: -ENODEV;
	ret = mailbox_xfer(bar, false, DUPLEX_CSR_CAPS, &value);
	if (ret || value != DUPLEX_SLOT_CAPS)
		return ret ?: -ENODEV;
	ret = mailbox_xfer(bar, false, CSR_PERSONA, &value);
	if (ret || value != 6)
		return ret ?: -ENODEV;
	ret = mailbox_xfer(bar, false, CSR_GENERATION, &value);
	if (ret || value != 1)
		return ret ?: -ENODEV;
	ret = mailbox_xfer(bar, false, CSR_EPOCH_A, &value);
	return ret ?: (value == 0 ? 0 : -ESTALE);
}

static int run_paced_duplex(struct diagnostic *diag, bool *fenced)
{
	const struct firmware *firmware;
	struct paced_group group = {};
	struct hk_config config = {
		.picture_count = HK_FPS * paced_seconds, .phase_timeout_ns = 2ULL * NSEC_PER_SEC,
	};
	struct hk_scheduler scheduler;
	struct duplex_linux context = {.diag = diag};
	struct pcm_journal_header *header;
	struct dentry *entry;
	void __iomem *bar = diag->bar;
	u32 input_limit, index;
	u64 stop;
	size_t extent, journal_bytes, group_bytes;
	int ret;

	ret = duplex_profile_ready(bar);
	if (ret)
		return ret;
	input_limit = HK_MAX_INPUT;
	config.generation = 1;
	config.epoch = 0;
	ret = request_firmware_direct(&firmware, paced_name, &diag->pdev->dev);
	if (ret)
		return ret;
	ret = paced_firmware_group(firmware, input_limit, &group);
	if (ret)
		goto put_firmware;
	for (index = 0; index < HK_GROUP; index++) {
		config.group[index] = (struct hk_fixture){
			.input = group.frames[index].packet, .oracle = group.frames[index].oracle,
			.input_bytes = group.frames[index].input_bytes, .output_bytes = group.frames[index].output_bytes,
			.keyframe = true,
		};
	}
	group_bytes = group.capture_bytes - HK_GROUP * sizeof(struct paced_picture);
	journal_bytes = sizeof(*header) + config.picture_count * sizeof(struct pcm_journal_row);
	extent = journal_bytes + group_bytes;
	if (extent > 39564216U) {
		ret = -E2BIG;
		goto put_firmware;
	}
	header = vzalloc(extent);
	if (!header) {
		ret = -ENOMEM;
		goto put_firmware;
	}
	ret = allocate_payload(diag, group.max_input, group.max_output + 32);
	if (ret)
		goto free_trace;
	stop = ktime_get_ns() + 2ULL * NSEC_PER_SEC;
	do {
		ret = duplex_drained(&context);
		if (ret <= 0)
			break;
		usleep_range(20, 60);
	} while (ktime_get_ns() < stop);
	if (ret) {
		ret = ret > 0 ? -ETIMEDOUT : ret;
		goto free_trace;
	}
	config.start_ns = ktime_get_ns() + 50ULL * NSEC_PER_MSEC;
	stop = config.start_ns + (paced_seconds + 60ULL) * NSEC_PER_SEC;
	context.cursor = (u8 *)(header + 1);
	context.end = (u8 *)header + journal_bytes;
	context.first_group = context.end;
	context.capture_end = (u8 *)header + extent;
	ret = hk_scheduler_init(&scheduler, &config);
	if (ret)
		goto free_trace;
	while (true) {
		if (signal_pending(current)) {
			ret = -EINTR;
			goto free_trace;
		}
		if (ktime_get_ns() >= stop) {
			ret = -ETIMEDOUT;
			goto free_trace;
		}
		ret = hk_scheduler_step(&scheduler, &duplex_ops, &context);
		if (ret < 0)
			goto free_trace;
		if (ret == HK_DONE)
			break;
		if (ret == HK_WAIT) {
			if (scheduler.next_upload == scheduler.completed) {
				ktime_t release = ns_to_ktime(config.start_ns + scheduler.next_upload * HK_PERIOD_NS);

				if (scheduler.next_upload < config.picture_count && ktime_before(ktime_get(), release)) {
					set_current_state(TASK_INTERRUPTIBLE);
					schedule_hrtimeout(&release, HRTIMER_MODE_ABS);
					continue;
				}
			}
			usleep_range(20, 60);
		}
	}
	if (context.cursor != context.end || context.first_group != context.capture_end) {
		ret = -EILSEQ;
		goto free_trace;
	}
	memcpy(header->magic, "HWPPCM01", sizeof(header->magic));
	header->fps = cpu_to_le32(HK_FPS);
	header->persona = cpu_to_le32(6);
	header->generation = cpu_to_le32(config.generation);
	header->epoch = cpu_to_le32(config.epoch);
	memcpy(header->manifest_sha256, pcm_manifest_sha256, sizeof(header->manifest_sha256));
	header->pictures = cpu_to_le32(config.picture_count);
	header->group_pictures = cpu_to_le32(HK_GROUP);
	header->start_ns = cpu_to_le64(config.start_ns);
	header->drained_ns = cpu_to_le64(ktime_get_ns());
	paced_capture.data = header;
	paced_capture.size = extent;
	entry = debugfs_create_blob("paced_capture.bin", 0400, paced_root, &paced_capture);
	if (IS_ERR_OR_NULL(entry)) {
		paced_capture.data = NULL;
		ret = IS_ERR(entry) ? PTR_ERR(entry) : -ENODEV;
		goto free_trace;
	}
	dev_info(&diag->pdev->dev, "HAWKEYE_NATIVE_PACED_DUPLEX_PASS sequence_count=%u capture_bytes=%zu\n",
		 config.picture_count, extent);
	ret = 0;
	goto put_firmware;

free_trace:
	vfree(header);
put_firmware:
	*fenced = !context.upload_pending && !context.upload_acked && !context.download_pending;
	release_firmware(firmware);
	return ret;
}
