// SPDX-License-Identifier: GPL-2.0-only
// Adapted from the CertusPro-NX Gen3 x4 evaluation's source/linux/cpnx_dma.c.
// One request moves a single padded I420 frame through the LPC7 loopback.
#include <linux/dma-mapping.h>
#include <linux/iopoll.h>
#include <linux/kref.h>
#include <linux/miscdevice.h>
#include <linux/module.h>
#include <linux/pci.h>
#include <linux/sizes.h>
#include <linux/uaccess.h>
#include <linux/vmalloc.h>

#include "lpc7.h"
#include "split_format.h"

enum {
	SIGNATURE = 0x00, STATUS = 0x04, C2H_BASE = 0x08, H2C_BASE = 0x0c,
	FRAME_BYTES = 0x10, CONFIG = 0x14, C2H_WORDS = 0x18, H2C_WORDS = 0x1c,
	COMMAND = 0x20, TAGS = 0x24, C2H_HI = 0x28, H2C_HI = 0x2c,
	FRAME_ID_LO = 0x30, FRAME_ID_HI = 0x34, SESSION_RESET = 0x38,
	SPLIT_STATE = 0x3c, SPLIT_GEN_LO = 0x40, SPLIT_GEN_HI = 0x44
};
#define LPC7_SIGNATURE 0x3743504cU
#define LPC7_TAGS 16
#define SPLIT_COMMITTED BIT(0)
#define TAGGED_PILOT_LIMIT 8192U
#define START BIT(0)
#define ABORT BIT(1)
#define BUSY BIT(0)
#define ABORTED BIT(7)
#define FENCE_ERROR BIT(6)
#define FRAME_TIMEOUT_US 250000

struct buffer {
	u32 *data;
	dma_addr_t dma;
};

struct pilot_cache {
	spinlock_t lock;
	u64 id, time[64], generation;
	u32 cursor, size, flags, q;
	bool enabled, split;
	u8 data[SPLIT_LIMIT];
};

struct lpc7 {
	struct pilot_cache pilot;
	struct pci_dev *pci;
	void __iomem *bar;
	struct buffer in, out;
	struct miscdevice misc;
	struct mutex lock;
	struct kref refs;
	bool opened, gone, failed, unsafe, session_ready;
};

#include "split.inc"
#include "pilot.inc"

static const struct pci_device_id ids[] = {
	{ PCI_DEVICE_SUB(0x1204, 0x9c25, 0x19aa, 0xe004) },
	{ }
};

static void release_lpc7(struct kref *ref)
{
	kvfree(container_of(ref, struct lpc7, refs));
}

static int open_lpc7(struct inode *inode, struct file *file)
{
	struct lpc7 *dev = container_of(file->private_data, struct lpc7, misc);
	int ret = -EBUSY;

	mutex_lock(&dev->lock);
	if (dev->gone || dev->failed)
		ret = -ENODEV;
	else if (!dev->opened) {
		dev->opened = true;
		kref_get(&dev->refs);
		file->private_data = dev;
		ret = nonseekable_open(inode, file);
	}
	mutex_unlock(&dev->lock);
	return ret;
}

static int close_lpc7(struct inode *inode, struct file *file)
{
	struct lpc7 *dev = file->private_data;

	mutex_lock(&dev->lock);
	pilot_begin(dev, 0, false, false);
	dev->opened = false;
	dev->session_ready = false;
	mutex_unlock(&dev->lock);
	kref_put(&dev->refs, release_lpc7);
	return 0;
}

static bool master_is(struct pci_dev *pci, bool enabled)
{
	u16 val;

	return !pci_read_config_word(pci, PCI_COMMAND, &val) &&
	       val != 0xffff && (val & PCI_COMMAND_MEMORY) &&
	       !!(val & PCI_COMMAND_MASTER) == enabled;
}

static int check_link(struct pci_dev *pci, u32 *link)
{
	u16 sta;

	if (pcie_capability_read_word(pci, PCI_EXP_LNKSTA, &sta) ||
	    (sta & PCI_EXP_LNKSTA_CLS) != PCI_EXP_LNKSTA_CLS_8_0GB ||
	    (sta & PCI_EXP_LNKSTA_NLW) != PCI_EXP_LNKSTA_NLW_X4 ||
	    (sta & PCI_EXP_LNKSTA_LT) ||
	    pcie_get_mps(pci) < 128 || pcie_get_readrq(pci) < 128)
		return -ENOLINK;
	*link = sta;
	return 0;
}

static bool signature_ok(struct lpc7 *dev)
{
	/* Check signature first. Other images have side effects on BAR reads. */
	return ioread32(dev->bar + SIGNATURE) == LPC7_SIGNATURE &&
	       ioread32(dev->bar + TAGS) == LPC7_TAGS;
}

static bool idle(struct lpc7 *dev)
{
	u32 status;

	if (!signature_ok(dev))
		return false;
	status = ioread32(dev->bar + STATUS);
	return !status || status == LPC7_DONE;
}

static bool disable_master(struct pci_dev *pci)
{
	pci_clear_master(pci);
	return master_is(pci, false) && pci_wait_for_pending_transaction(pci);
}

/* An ordinary completion proves the endpoint received its final fence.
 * On timeout, leave BME active only for the bounded abort/drain interval.
 * PCIe Transactions Pending alone cannot prove the posted writes arrived.
 */
static int finish(struct lpc7 *dev, struct lpc7_frame *frame)
{
	struct pci_dev *pci = dev->pci;
	bool aborted = false, fenced, disabled;
	u32 status;
	int ret;

	ret = read_poll_timeout(pilot_status, status, (status & (BUSY | LPC7_DONE)) ==
				LPC7_DONE || status == U32_MAX,
				50, FRAME_TIMEOUT_US, true, dev);
	if (ret && signature_ok(dev)) {
		aborted = true;
		iowrite32(ABORT, dev->bar + COMMAND);
		read_poll_timeout(ioread32, status, (status & (BUSY | LPC7_DONE)) ==
				  LPC7_DONE || status == U32_MAX,
				  100, FRAME_TIMEOUT_US, true, dev->bar + STATUS);
	}
	/* A valid pilot can become visible between the last regular poll and
	 * an upper abort. Preserve its snapshot before ending the transaction.
	 */
	if (dev->pilot.split && status != U32_MAX)
		split_scan(dev);
	disabled = disable_master(pci);
	frame->status = status;
	fenced = signature_ok(dev) && (status == LPC7_DONE ||
		 (aborted && (status & (BUSY | LPC7_DONE | FENCE_ERROR | ABORTED)) ==
		  (LPC7_DONE | ABORTED)));
	if (!fenced || !disabled) {
		dev->unsafe = true;
		dev_crit(&pci->dev, "Unproven DMA drain status=%#x BME-off-and-idle=%d. Buffers quarantined\n",
			 status, disabled);
		return -EIO;
	}
	if (ret)
		return -ETIMEDOUT;
	frame->h2c_words = ioread32(dev->bar + H2C_WORDS);
	frame->c2h_words = ioread32(dev->bar + C2H_WORDS);
	if (frame->h2c_words != LPC7_WORDS || frame->c2h_words != expected_output_words(dev) ||
	    ioread32(dev->bar + H2C_HI) || ioread32(dev->bar + C2H_HI) ||
	    ioread32(dev->bar + STATUS) != LPC7_DONE)
		return -EIO;
	return check_link(pci, &frame->link);
}

static int transfer(struct lpc7 *dev, struct lpc7_frame *frame)
{
	struct pci_dev *pci = dev->pci;
	u32 requester = PCI_DEVID(pci->bus->number, pci->devfn);
	u64 start;
	int ret;

	if (dev->gone)
		return -ENODEV;
	if (dev->failed)
		return -EIO;
	if (!dev->session_ready)
		return -EPERM;
	if (copy_from_user(dev->in.data, u64_to_user_ptr(frame->input), LPC7_BYTES))
		return -EFAULT;

	/* The final 16-byte trailer must be written by the endpoint. */
	memset(dev->out.data, 0xa5, SZ_4M);

	ret = check_link(pci, &frame->link);
	if (ret || !master_is(pci, false) || !idle(dev)) {
		pci_clear_master(pci);
		dev->failed = true;
		return ret ?: -EIO;
	}
	iowrite32(lower_32_bits(dev->out.dma), dev->bar + C2H_BASE);
	iowrite32(lower_32_bits(dev->in.dma), dev->bar + H2C_BASE);
	iowrite32(LPC7_BYTES, dev->bar + FRAME_BYTES);
	iowrite32(lower_32_bits(frame->frame_id), dev->bar + FRAME_ID_LO);
	iowrite32(upper_32_bits(frame->frame_id), dev->bar + FRAME_ID_HI);
	/* Config[7:3] = 16 tags, [2:1] = MRd 128 B, [0] = MWr 128 B. */
	iowrite32((requester << 16) | (LPC7_TAGS << 3) |
		  (dev->pilot.split ? BIT(9) : dev->pilot.enabled ? BIT(8) : 0),
		  dev->bar + CONFIG);
	if (!idle(dev)) {
		dev->failed = true;
		return -EIO;
	}

	if (dev->pilot.split)
		dev->pilot.generation = split_generation(dev) + 1;
	dma_wmb();
	start = ktime_get_ns();
	pci_set_master(pci);
	if (!master_is(pci, true)) {
		pci_clear_master(pci);
		dev->failed = true;
		return -EIO;
	}
	iowrite32(START, dev->bar + COMMAND);
	ret = finish(dev, frame);
	frame->dma_ns = ktime_get_ns() - start;
	if (!ret) {
		const __le32 *trailer = (__le32 *)dev->out.data + LPC7_RESULT_BYTES / 4 - 4;
		u32 end = expected_output_words(dev) * 4;

		dma_rmb();
		if (ioread32(dev->bar + FRAME_ID_LO) != lower_32_bits(frame->frame_id) ||
		    ioread32(dev->bar + FRAME_ID_HI) != upper_32_bits(frame->frame_id) ||
		    le32_to_cpu(trailer[0]) != 0x37525043U ||
		    le32_to_cpu(trailer[1]) > LPC7_RESULT_BYTES - 16 ||
		    trailer[2] || trailer[3] ||
		    memchr_inv((u8 *)dev->out.data + end, 0xa5, SZ_4M - end) ||
		    (dev->pilot.split && !split_verify(dev)))
			ret = -EBADMSG;
	}
	if (ret) {
		dev->failed = true;
		dev_err(&pci->dev, "LPC7 transfer failed rc=%d status=%#x H2C=%u C2H=%u\n",
			ret, frame->status, frame->h2c_words, frame->c2h_words);
		return ret;
	}
	if (dev->pilot.enabled && !dev->pilot.split && !pilot_verify(dev))
		return -EBADMSG;
	return copy_to_user(u64_to_user_ptr(frame->output), dev->out.data, LPC7_RESULT_BYTES) ?
	       -EFAULT : 0;
}

static long ioctl_lpc7(struct file *file, unsigned int cmd, unsigned long arg)
{
	struct lpc7 *dev = file->private_data;
	void __user *user = (void __user *)arg;
	struct lpc7_frame frame = {};
	int ret;

	if (cmd == LPC7_PILOT)
		return pilot_read(dev, user);
	if (cmd == LPC7_RESET) {
		u32 reset_status;
		if (mutex_lock_interruptible(&dev->lock))
			return -ERESTARTSYS;
		pilot_begin(dev, 0, false, false);
		dev->session_ready = false;
		if (dev->gone || dev->failed || !master_is(dev->pci, false) || !idle(dev))
			ret = -EIO;
		else {
			iowrite32(1, dev->bar + SESSION_RESET);
			ret = read_poll_timeout(ioread32, reset_status,
					reset_status == 0 || reset_status == U32_MAX,
					50, FRAME_TIMEOUT_US, true, dev->bar + SESSION_RESET);
			if (!ret && (reset_status != 0 || !idle(dev)))
				ret = -EIO;
		}
		if (!ret)
			dev->session_ready = true;
		else
			dev->failed = true;
		mutex_unlock(&dev->lock);
		return ret;
	}
	if (cmd != LPC7_FRAME && cmd != LPC7_TAGGED && cmd != LPC7_SPLIT)
		return -ENOTTY;
	if (copy_from_user(&frame, user, offsetof(struct lpc7_frame, dma_ns)))
		return -EFAULT;
	if (mutex_lock_interruptible(&dev->lock))
		return -ERESTARTSYS;
	pilot_begin(dev, frame.frame_id, cmd != LPC7_FRAME, cmd == LPC7_SPLIT);
	ret = transfer(dev, &frame);
	if (cmd == LPC7_TAGGED) {
		spin_lock(&dev->pilot.lock);
		dev->pilot.flags = ret ? PILOT_ABORT : (PILOT_COMPLETE | PILOT_FENCED);
		spin_unlock(&dev->pilot.lock);
	} else if (cmd == LPC7_SPLIT && ret) {
		spin_lock(&dev->pilot.lock);
		if (!(dev->pilot.flags & PILOT_FENCED))
			dev->pilot.flags = PILOT_ABORT;
		spin_unlock(&dev->pilot.lock);
	}
	mutex_unlock(&dev->lock);
	if (ret)
		return ret;
	return copy_to_user(user, &frame, sizeof(frame)) ? -EFAULT : 0;
}

static const struct file_operations fops = {
	.owner = THIS_MODULE,
	.open = open_lpc7,
	.release = close_lpc7,
	.unlocked_ioctl = ioctl_lpc7,
	.compat_ioctl = compat_ptr_ioctl,
};

static int alloc_buffer(struct pci_dev *pci, struct buffer *buf)
{
	buf->data = dma_alloc_coherent(&pci->dev, SZ_4M, &buf->dma, GFP_KERNEL);
	if (!buf->data)
		return -ENOMEM;
	if (!buf->dma || upper_32_bits(buf->dma) || !IS_ALIGNED(buf->dma, SZ_4M))
		return -ERANGE;
	return 0;
}

static void free_buffers(struct lpc7 *dev)
{
	struct device *parent = &dev->pci->dev;

	if (dev->unsafe) {
		dev_crit(parent, "Retaining two coherent buffers until host restart after unsafe drain\n");
		return;
	}
	if (dev->in.data)
		dma_free_coherent(parent, SZ_4M, dev->in.data, dev->in.dma);
	if (dev->out.data)
		dma_free_coherent(parent, SZ_4M, dev->out.data, dev->out.dma);
}

static void restore_disabled(void *context)
{
	struct pci_dev *pci = context;

	pci_clear_master(pci);
	/* Admission requires the initially disabled endpoint's command word 0. */
	pci_write_config_word(pci, PCI_COMMAND, 0);
}

static int probe_lpc7(struct pci_dev *pci, const struct pci_device_id *id)
{
	struct pci_dev *bridge = pci_upstream_bridge(pci);
	struct lpc7 *dev;
	u32 link;
	u16 cmd;
	int ret;

	if (!pci_match_id(ids, pci) || strcmp(pci_name(pci), LPC7_BDF) ||
	    !bridge || strcmp(pci_name(bridge), "0000:06:00.0") ||
	    !pci_upstream_bridge(bridge) ||
	    strcmp(pci_name(pci_upstream_bridge(bridge)), "0000:05:00.0") ||
	    !pci_is_pcie(pci) || pci_is_enabled(pci) ||
	    pci_read_config_word(pci, PCI_COMMAND, &cmd) || cmd ||
	    !(pci_resource_flags(pci, 0) & IORESOURCE_MEM) ||
	    (pci_resource_flags(pci, 0) & IORESOURCE_PREFETCH) ||
	    !pci_resource_start(pci, 0) || pci_resource_len(pci, 0) != SZ_4K)
		return -ENODEV;
	ret = check_link(pci, &link);
	if (ret)
		return ret;
	ret = pcim_enable_device(pci);
	if (ret)
		return ret;
	ret = devm_add_action_or_reset(&pci->dev, restore_disabled, pci);
	if (ret)
		return ret;
	if (!master_is(pci, false))
		return -EIO;
	dev = kvzalloc(sizeof(*dev), GFP_KERNEL);
	if (!dev)
		return -ENOMEM;
	dev->pci = pci;
	kref_init(&dev->refs);
	mutex_init(&dev->lock);
	spin_lock_init(&dev->pilot.lock);
	dev->bar = pcim_iomap_region(pci, 0, LPC7_NAME);
	if (IS_ERR(dev->bar)) {
		ret = PTR_ERR(dev->bar);
		goto fail;
	}
	if (!idle(dev)) {
		ret = -ENODEV;
		goto fail;
	}
	ret = dma_set_mask_and_coherent(&pci->dev, DMA_BIT_MASK(32));
	if (ret)
		goto fail;
	ret = alloc_buffer(pci, &dev->in);
	if (ret)
		goto fail;
	ret = alloc_buffer(pci, &dev->out);
	if (ret || dev->in.dma == dev->out.dma) {
		ret = ret ?: -EINVAL;
		goto fail;
	}
	dev->misc.minor = MISC_DYNAMIC_MINOR;
	dev->misc.name = LPC7_NAME;
	dev->misc.fops = &fops;
	dev->misc.parent = &pci->dev;
	dev->misc.mode = 0600;
	pci_set_drvdata(pci, dev);
	ret = misc_register(&dev->misc);
	if (!ret)
		return 0;
fail:
	free_buffers(dev);
	kref_put(&dev->refs, release_lpc7);
	return ret;
}

static void remove_lpc7(struct pci_dev *pci)
{
	struct lpc7 *dev = pci_get_drvdata(pci);

	misc_deregister(&dev->misc);
	mutex_lock(&dev->lock);
	dev->gone = true;
	pilot_begin(dev, 0, false, false);
	pci_clear_master(pci);
	free_buffers(dev);
	mutex_unlock(&dev->lock);
	kref_put(&dev->refs, release_lpc7);
}

/* Deliberately no autoload alias. This is a temporary bench driver. */
static struct pci_driver lpc7_driver = {
	.name = "lpc7",
	.id_table = ids,
	.probe = probe_lpc7,
	.remove = remove_lpc7,
};
module_pci_driver(lpc7_driver);

MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("CertusPro-NX LPC7 Round 16, progressive split pilot completion");
MODULE_VERSION("7.1");
