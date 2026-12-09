// SPDX-License-Identifier: GPL-2.0
#include <linux/dma-mapping.h>
#include <linux/fs.h>
#include <linux/iopoll.h>
#include <linux/kref.h>
#include <linux/miscdevice.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/pci.h>
#include <linux/sizes.h>
#include <linux/slab.h>
#include <linux/uaccess.h>

#include "scu200_transcode.h"

enum codec_register {
    SIGNATURE = 0x00, CONTROL = 0x04, LENGTH = 0x08, CAPACITY = 0x0c,
    INPUT_LO = 0x10, INPUT_HI = 0x14, OUTPUT_LO = 0x18, OUTPUT_HI = 0x1c,
    PTS_LO = 0x20, PTS_HI = 0x24, TAG = 0x28,
    OUT_PTS_LO = 0x2c, OUT_PTS_HI = 0x30, OUT_TAG = 0x34, OUT_LENGTH = 0x38,
    OUT_CAPACITY = 0x40, FLAGS = 0x44, ERROR_CODE = 0x48,
    CYCLES_LO = 0x4c, CYCLES_HI = 0x50,
};

enum codec_queue_register {
    QUEUE_DEPTH = 0x04, QUEUE_STATUS = 0x08, QUEUE_EPOCH = 0x0c,
    SQ_TAIL = 0x10, CQ_TAIL = 0x14, CQ_HEAD = 0x18, QUEUE_RESET = 0x1c,
    QUEUE_CAPACITY = 0x20, QUEUE_INPUT_CAPACITY = 0x24, QUEUE_INPUT_FORMAT = 0x28,
    SQ_BASE = 0x40, CQ_BASE = 0x100, SLOT_STRIDE = 0x40,
    AVC_SIGNATURE = 0x180, AVC_STATUS = 0x184, AVC_BYTES = 0x188, AVC_CRC = 0x18c,
};

#define CODEC_BUSY BIT(0)
#define CODEC_SUBMIT BIT(0)
#define CODEC_RESET BIT(1)
#define CODEC_ALIGNMENT 32U
#define CODEC_TIMEOUT_US 2000000
#define QUEUE_READY BIT(0)
#define QUEUE_RESET_ACK BIT(2)
#define QUEUE_ERROR BIT(4)
static unsigned int job_timeout_ms = CODEC_TIMEOUT_US / 1000;
module_param(job_timeout_ms, uint, 0444);
MODULE_PARM_DESC(job_timeout_ms, "Job timeout in milliseconds (longer for software RTL models)");

struct codec_slot {
    u8 *input;
    u8 *output;
    dma_addr_t addr_in;
    dma_addr_t addr_out;
    u64 pts;
    u32 tag;
    u32 capacity;
};

struct codec_card {
    struct kref lifetime;
    struct miscdevice misc;
    struct mutex lock;
    struct pci_dev *pdev;
    void __iomem *bar;
    struct codec_slot slots[SCU200_CODEC_QUEUED_DEPTH];
    u32 signature;
    u32 queue_depth;
    u32 epoch;
    u32 submitted;
    u32 retired;
    u32 capacity;
    u32 input_capacity;
    u32 input_format;
    bool opened;
    bool detached;
    bool poisoned;
    bool initialized;
    char name[sizeof("scu200-codec-0000:00:00.0")];
};

static void codec_free(struct kref *ref)
{
    kfree(container_of(ref, struct codec_card, lifetime));
}

static void codec_write64(struct codec_card *card, u32 lo, u64 data)
{
    writel(lower_32_bits(data), card->bar + lo);
    writel(upper_32_bits(data), card->bar + lo + 4);
}

static u64 codec_read64(struct codec_card *card, u32 lo)
{
    u32 low = readl(card->bar + lo);
    u32 high = readl(card->bar + lo + 4);

    return ((u64)high << 32) | low;
}

static int codec_reset(struct codec_card *card)
{
    u32 flags;
    int ret;

    if (readl(card->bar + CONTROL) & CODEC_BUSY)
        return -EBUSY;
    card->initialized = false;
    writel(CODEC_RESET, card->bar + CONTROL);
    ret = readl_poll_timeout(card->bar + FLAGS, flags,
                            flags != U32_MAX && (flags & SCU200_CODEC_NEEDS_INDEPENDENT),
                            10, CODEC_TIMEOUT_US);
    card->initialized = !ret;
    return ret;
}

static int codec_submit(struct codec_card *card, void __user *arg)
{
    struct codec_slot *slot = &card->slots[0];
    struct scu200_codec_job job;
    u32 status;
    int ret;

    if (!card->initialized)
        return -EPIPE;
    if (readl(card->bar + CONTROL) & CODEC_BUSY)
        return -EBUSY;
    if (copy_from_user(&job, arg, sizeof(job)))
        return -EFAULT;
    if (!job.input_bytes || job.input_bytes > card->capacity ||
        !job.output_capacity || job.output_capacity > card->capacity ||
        job.output_capacity % CODEC_ALIGNMENT)
        return -EINVAL;
    if (copy_from_user(slot->input, u64_to_user_ptr(job.input), job.input_bytes))
        return -EFAULT;
    memset(slot->input + job.input_bytes, 0,
           ALIGN(job.input_bytes, CODEC_ALIGNMENT) - job.input_bytes);

    writel(job.input_bytes, card->bar + LENGTH);
    writel(job.output_capacity, card->bar + OUT_CAPACITY);
    codec_write64(card, INPUT_LO, slot->addr_in);
    codec_write64(card, OUTPUT_LO, slot->addr_out);
    codec_write64(card, PTS_LO, job.pts);
    writel(job.tag, card->bar + TAG);
    dma_wmb();
    writel(CODEC_SUBMIT, card->bar + CONTROL);
    ret = readl_poll_timeout(card->bar + CONTROL, status,
                            (status & (CODEC_BUSY | SCU200_CODEC_DONE)) == SCU200_CODEC_DONE,
                            20, 1000UL * clamp(job_timeout_ms, 1U, 30000U));
    if (ret) {
        card->poisoned = true;
        pci_clear_master(card->pdev);
        dev_err(&card->pdev->dev, "codec timeout with DMA buffers retained, status=%#x\n", status);
        return ret;
    }
    dma_rmb();
    job.status = status;
    job.result_pts = codec_read64(card, OUT_PTS_LO);
    job.result_tag = readl(card->bar + OUT_TAG);
    job.output_bytes = readl(card->bar + OUT_LENGTH);
    job.flags = readl(card->bar + FLAGS);
    job.error_code = readl(card->bar + ERROR_CODE);
    job.cycles = codec_read64(card, CYCLES_LO);
    if (!(status & SCU200_CODEC_ERROR)) {
        if (!job.output_bytes || job.output_bytes > job.output_capacity || job.error_code ||
            job.result_pts != job.pts || job.result_tag != job.tag) {
            card->initialized = false;
            return -EPROTO;
        }
        if (copy_to_user(u64_to_user_ptr(job.output), slot->output, job.output_bytes)) {
            card->initialized = false;
            return -EFAULT;
        }
    }
    if (copy_to_user(arg, &job, sizeof(job))) {
        card->initialized = false;
        return -EFAULT;
    }
    return 0;
}

static int codec_queue_reset(struct codec_card *card)
{
    u32 old_epoch = readl(card->bar + QUEUE_EPOCH);
    u32 status;
    int ret;

    card->initialized = false;
    writel(1, card->bar + QUEUE_RESET);
    ret = readl_poll_timeout(card->bar + QUEUE_STATUS, status,
                            status != U32_MAX && (status & (QUEUE_READY | QUEUE_RESET_ACK)) ==
                            (QUEUE_READY | QUEUE_RESET_ACK) &&
                            readl(card->bar + QUEUE_EPOCH) == old_epoch + 1,
                            20, CODEC_TIMEOUT_US);
    if (ret)
        return ret;
    card->epoch = old_epoch + 1;
    card->submitted = 0;
    card->retired = 0;
    card->initialized = true;
    return 0;
}

static int codec_queue_status(struct codec_card *card)
{
    u32 status;

    if (!card->initialized)
        return -EPIPE;
    status = readl(card->bar + QUEUE_STATUS);
    if (status == U32_MAX || status & QUEUE_ERROR ||
        readl(card->bar + QUEUE_EPOCH) != card->epoch) {
        card->initialized = false;
        return -EIO;
    }
    return status & QUEUE_READY ? 0 : -EAGAIN;
}

static int codec_queue_enqueue(struct codec_card *card, void __user *arg)
{
    u32 seq = card->submitted;
    u32 index = seq & 1;
    u32 base = SQ_BASE + index * SLOT_STRIDE;
    struct codec_slot *slot = &card->slots[index];
    struct scu200_codec_job job;
    int ret = codec_queue_status(card);

    if (ret)
        return ret;
    if (seq - card->retired >= card->queue_depth)
        return -EAGAIN;
    if (copy_from_user(&job, arg, sizeof(job)))
        return -EFAULT;
    if (!job.input_bytes || job.input_bytes > card->input_capacity || !job.output_capacity ||
        job.output_capacity > card->capacity || job.output_capacity % CODEC_ALIGNMENT)
        return -EINVAL;
    if (copy_from_user(slot->input, u64_to_user_ptr(job.input), job.input_bytes))
        return -EFAULT;
    memset(slot->input + job.input_bytes, 0, ALIGN(job.input_bytes, CODEC_ALIGNMENT) - job.input_bytes);
    slot->pts = job.pts;
    slot->tag = job.tag;
    slot->capacity = job.output_capacity;

    writel(seq, card->bar + base);
    writel(card->epoch, card->bar + base + 4);
    writel(job.tag, card->bar + base + 8);
    writel(job.input_bytes, card->bar + base + 12);
    writel(job.output_capacity, card->bar + base + 16);
    codec_write64(card, base + 20, slot->addr_in);
    codec_write64(card, base + 28, slot->addr_out);
    codec_write64(card, base + 36, job.pts);
    writel(0, card->bar + base + 44);
    dma_wmb();
    writel(++card->submitted, card->bar + SQ_TAIL);
    return 0;
}

static int codec_queue_reap(struct codec_card *card, void __user *arg)
{
    u32 seq = card->retired;
    u32 index = seq & 1;
    u32 base = CQ_BASE + index * SLOT_STRIDE;
    const struct codec_slot *slot = &card->slots[index];
    struct scu200_codec_job user, job = {};
    u32 available, transferred;
    int ret = codec_queue_status(card);

    if (ret)
        return ret;
    if (card->submitted == seq)
        return -EAGAIN;
    available = readl(card->bar + CQ_TAIL) - seq;
    if (!available)
        return -EAGAIN;
    if (available > card->submitted - seq || readl(card->bar + base) != seq ||
        readl(card->bar + base + 4) != card->epoch)
        goto invalid;

    dma_rmb();
    job.result_tag = readl(card->bar + base + 8);
    job.flags = readl(card->bar + base + 12);
    job.output_bytes = readl(card->bar + base + 16);
    job.error_code = readl(card->bar + base + 20);
    job.result_pts = codec_read64(card, base + 24);
    job.cycles = codec_read64(card, base + 32);
    transferred = readl(card->bar + base + 40);
    if (job.result_tag != slot->tag || job.result_pts != slot->pts || job.error_code > 6 ||
        transferred > slot->capacity || (job.flags & ~SCU200_CODEC_KEYFRAME) ||
        (!job.error_code && (!job.output_bytes || transferred != job.output_bytes)))
        goto invalid;

    if (copy_from_user(&user, arg, sizeof(user)))
        return -EFAULT;
    job.output = user.output;
    job.output_capacity = user.output_capacity;
    job.status = SCU200_CODEC_DONE;
    if (job.error_code) {
        job.status |= SCU200_CODEC_ERROR;
        job.output_bytes = 0;
    } else {
        if (job.output_bytes > user.output_capacity)
            return -ENOSPC;
        if (copy_to_user(u64_to_user_ptr(user.output), slot->output, job.output_bytes))
            return -EFAULT;
    }
    if (copy_to_user(arg, &job, sizeof(job)))
        return -EFAULT;
    writel(++card->retired, card->bar + CQ_HEAD);
    return 0;

invalid:
    card->initialized = false;
    return -EPROTO;
}

static int codec_avc_selftest(struct codec_card *card, void __user *arg)
{
    struct scu200_avc_selftest result;
    u32 signature;

    if (pci_resource_len(card->pdev, 0) < AVC_CRC + sizeof(u32))
        return -EOPNOTSUPP;
    signature = readl(card->bar + AVC_SIGNATURE);
    if (signature == U32_MAX)
        return -ENODEV;
    if (signature != 0x31435641U) /* ASCII AVC1 */
        return -EOPNOTSUPP;
    result.status = readl(card->bar + AVC_STATUS);
    if (!result.status)
        return -EAGAIN;
    if (result.status != SCU200_AVC_SELFTEST_PASS && result.status != SCU200_AVC_SELFTEST_FAIL)
        return -EIO;
    result.encoded_bytes = readl(card->bar + AVC_BYTES);
    result.crc32 = readl(card->bar + AVC_CRC);
    return copy_to_user(arg, &result, sizeof(result)) ? -EFAULT : 0;
}

static long codec_ioctl(struct file *file, unsigned int op, unsigned long user_arg)
{
    struct codec_card *card = file->private_data;
    void __user *arg = (void __user *)user_arg;
    bool queued = card->signature == SCU200_CODEC_QUEUED_SIGNATURE;
    const struct scu200_codec_info info = {
        .signature = card->signature, .capacity = card->capacity,
        .queue_depth = card->queue_depth,
    };
    const struct scu200_codec_limits limits = {
        .input_capacity = card->input_capacity, .output_capacity = card->capacity,
    };
    long ret;

    ret = mutex_lock_interruptible(&card->lock);
    if (ret)
        return ret;
    if (card->detached || readl(card->bar + SIGNATURE) != card->signature)
        ret = -ENODEV;
    else if (card->poisoned)
        ret = -EIO;
    else if (op == SCU200_CODEC_INFO)
        ret = copy_to_user(arg, &info, sizeof(info)) ? -EFAULT : 0;
    else if (op == SCU200_CODEC_LIMITS)
        ret = copy_to_user(arg, &limits, sizeof(limits)) ? -EFAULT : 0;
    else if (op == SCU200_CODEC_INPUT_FORMAT)
        ret = copy_to_user(arg, &card->input_format, sizeof(card->input_format)) ? -EFAULT : 0;
    else if (op == SCU200_CODEC_AVC_SELFTEST && queued)
        ret = codec_avc_selftest(card, arg);
    else if (op == SCU200_CODEC_RESET)
        ret = queued ? codec_queue_reset(card) : codec_reset(card);
    else if (op == SCU200_CODEC_JOB && !queued)
        ret = codec_submit(card, arg);
    else if (op == SCU200_CODEC_ENQUEUE && queued)
        ret = codec_queue_enqueue(card, arg);
    else if (op == SCU200_CODEC_REAP && queued)
        ret = codec_queue_reap(card, arg);
    else
        ret = -ENOTTY;
    mutex_unlock(&card->lock);
    return ret;
}

static int codec_open(struct inode *inode, struct file *file)
{
    struct codec_card *card = container_of(file->private_data, struct codec_card, misc);
    int ret = 0;

    mutex_lock(&card->lock);
    if (card->detached)
        ret = -ENODEV;
    else if (card->opened)
        ret = -EBUSY;
    else {
        card->opened = true;
        card->initialized = false;
        kref_get(&card->lifetime);
        file->private_data = card;
    }
    mutex_unlock(&card->lock);
    return ret ? ret : nonseekable_open(inode, file);
}

static int codec_release(struct inode *inode, struct file *file)
{
    struct codec_card *card = file->private_data;

    mutex_lock(&card->lock);
    if (!card->detached && card->signature == SCU200_CODEC_QUEUED_SIGNATURE &&
        card->submitted != card->retired && readl(card->bar + SIGNATURE) == card->signature &&
        codec_queue_reset(card))
        dev_warn(&card->pdev->dev, "queued jobs still draining at close; DMA mappings retained\n");
    card->opened = false;
    card->initialized = false;
    mutex_unlock(&card->lock);
    kref_put(&card->lifetime, codec_free);
    return 0;
}

static const struct file_operations codec_fops = {
    .owner = THIS_MODULE,
    .open = codec_open,
    .release = codec_release,
    .unlocked_ioctl = codec_ioctl,
#ifdef CONFIG_COMPAT
    .compat_ioctl = compat_ptr_ioctl,
#endif
};

static int codec_probe(struct pci_dev *pdev, const struct pci_device_id *id)
{
    struct codec_card *card;
    void __iomem *bar;
    u32 capacity, input_capacity = 0, input_format = 0, signature;
    u32 queue_depth = SCU200_CODEC_QUEUE_DEPTH;
    int ret = pcim_enable_device(pdev);

    if (ret)
        return ret;
    if (!(pci_resource_flags(pdev, 0) & IORESOURCE_MEM) ||
        pci_resource_len(pdev, 0) < CYCLES_HI + sizeof(u32))
        return -ENODEV;
    bar = pcim_iomap_region(pdev, 0, KBUILD_MODNAME);
    if (IS_ERR(bar))
        return PTR_ERR(bar);
    signature = readl(bar + SIGNATURE);
    if (signature == SCU200_CODEC_SIGNATURE) {
        if (readl(bar + CONTROL) & CODEC_BUSY)
            return -EBUSY;
        capacity = readl(bar + CAPACITY);
    } else if (signature == SCU200_CODEC_QUEUED_SIGNATURE) {
        if (pci_resource_len(pdev, 0) < CQ_BASE + SLOT_STRIDE * SCU200_CODEC_QUEUED_DEPTH)
            return -ENODEV;
        queue_depth = readl(bar + QUEUE_DEPTH);
        if (queue_depth != SCU200_CODEC_QUEUED_DEPTH)
            return -ENODEV;
        capacity = readl(bar + QUEUE_CAPACITY);
        input_capacity = readl(bar + QUEUE_INPUT_CAPACITY);
        input_format = readl(bar + QUEUE_INPUT_FORMAT);
    } else {
        return -ENODEV;
    }
    if (!capacity || capacity > (signature == SCU200_CODEC_QUEUED_SIGNATURE ? SZ_4M : SZ_1M) ||
        capacity % CODEC_ALIGNMENT ||
        input_capacity > SZ_4M || input_capacity % CODEC_ALIGNMENT)
        return -EINVAL;
    if (!input_capacity)
        input_capacity = capacity;
    ret = dma_set_mask_and_coherent(&pdev->dev, DMA_BIT_MASK(64));
    if (ret)
        return ret;
    card = kzalloc(sizeof(*card), GFP_KERNEL);
    if (!card)
        return -ENOMEM;
    kref_init(&card->lifetime);
    mutex_init(&card->lock);
    card->pdev = pdev;
    card->bar = bar;
    card->signature = signature;
    card->queue_depth = queue_depth;
    card->capacity = capacity;
    card->input_capacity = input_capacity;
    card->input_format = input_format;
    for (unsigned int index = 0; index < queue_depth; index++) {
        struct codec_slot *slot = &card->slots[index];

        slot->input = dmam_alloc_coherent(&pdev->dev, input_capacity, &slot->addr_in, GFP_KERNEL);
        slot->output = dmam_alloc_coherent(&pdev->dev, capacity, &slot->addr_out, GFP_KERNEL);
        if (!slot->input || !slot->output) {
            ret = -ENOMEM;
            goto free_card;
        }
    }
    snprintf(card->name, sizeof(card->name), "scu200-codec-%s", pci_name(pdev));
    card->misc.minor = MISC_DYNAMIC_MINOR;
    card->misc.name = card->name;
    card->misc.fops = &codec_fops;
    card->misc.parent = &pdev->dev;
    card->misc.mode = 0600;
    pci_set_drvdata(pdev, card);
    pci_set_master(pdev);
    ret = misc_register(&card->misc);
    if (!ret)
        return 0;
    pci_clear_master(pdev);
    pci_set_drvdata(pdev, NULL);
free_card:
    kref_put(&card->lifetime, codec_free);
    return ret;
}

static void codec_remove(struct pci_dev *pdev)
{
    struct codec_card *card = pci_get_drvdata(pdev);

    misc_deregister(&card->misc);
    mutex_lock(&card->lock);
    card->detached = true;
    if (card->signature == SCU200_CODEC_QUEUED_SIGNATURE && card->submitted != card->retired &&
        readl(card->bar + SIGNATURE) == card->signature && codec_queue_reset(card))
        dev_warn(&pdev->dev, "queued reset did not acknowledge before device removal\n");
    pci_clear_master(pdev);
    if (!pci_wait_for_pending_transaction(pdev))
        dev_warn(&pdev->dev, "PCIe transactions did not drain before removal\n");
    mutex_unlock(&card->lock);
    pci_set_drvdata(pdev, NULL);
    kref_put(&card->lifetime, codec_free);
}

static const struct pci_device_id codec_ids[] = {
    { PCI_DEVICE(0x10ee, 0xd004) },
    { }
};
MODULE_DEVICE_TABLE(pci, codec_ids);

static struct pci_driver codec_driver = {
    .name = KBUILD_MODNAME,
    .id_table = codec_ids,
    .probe = codec_probe,
    .remove = codec_remove,
};
module_pci_driver(codec_driver);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("SCU200 codec DMA with legacy and queued endpoints");
