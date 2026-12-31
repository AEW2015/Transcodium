// SPDX-License-Identifier: GPL-2.0-only
#include <linux/delay.h>
#include <linux/dma-mapping.h>
#include <linux/fs.h>
#include <linux/ktime.h>
#include <linux/miscdevice.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/pci.h>
#include <linux/sizes.h>
#include <linux/slab.h>
#include <linux/uaccess.h>
#include "hawkeye_m6_abi.h"
#include "m6_build.h"
#include "m6_ioctl.h"

#define ENDPOINT "0000:02:00.0"
#define ROOT_PORT "0000:00:01.1"
#define BAR_SHIFT 0x100u
#define PERSONA 1u
#define STREAM 101u
#define TIMEOUT_NS (2ull * NSEC_PER_SEC)
#define GUARD 0xa7u
#define GUARD_BYTES 28u

struct dma_area {
    void *cpu;
    dma_addr_t addr;
    u32 bytes;
};

struct slot {
    struct dma_area input, output;
    struct hk_m6_descriptor dest;
    u64 deadline;
    bool copying;
};

struct card {
    struct pci_dev *pdev;
    void __iomem *bar;
    struct file *owner;
    struct slot slots[HK_M6_SLOTS];
    u64 start;
    u32 sent, retired, request;
    u16 initial_command;
    bool arm_attempted, parked, dma_used, quarantined;
    u32 boot, opens;
};

static DEFINE_MUTEX(gate);
static struct card *endpoint;
static int probe_result = -ENODEV;
/* The administrator supplies the exact authorized firmware pair and deadline.
 * Loading the module never flashes or resets the board. */
static char *image, *sof;
static unsigned long valid_until;
module_param(image, charp, 0400);
module_param(sof, charp, 0400);
module_param(valid_until, ulong, 0444);
#define SESSION_LIMIT 108000u
/* Wall-clock rollback cannot extend an already active test window. */
static u64 boot_deadline;

static bool expired(void)
{
    return ktime_get_real_seconds() >= valid_until ||
           ktime_get_boottime_seconds() >= boot_deadline;
}

static unsigned long effective_expiry(void)
{
    u64 now = ktime_get_boottime_seconds();
    u64 left = now < boot_deadline ? boot_deadline - now : 0;

    return min_t(u64, valid_until, ktime_get_real_seconds() + left);
}


static bool live_ids(struct pci_dev *pdev)
{
    struct pci_dev *root = pci_upstream_bridge(pdev);
    u32 id;

    return root && !pci_channel_offline(pdev) &&
        root->vendor == 0x8086 && root->device == 0x1905 &&
        !pci_read_config_dword(root, PCI_VENDOR_ID, &id) && id == 0x19058086u &&
        pdev->vendor == 0x1172 && pdev->device == 0xa149 &&
        !pci_read_config_dword(pdev, PCI_VENDOR_ID, &id) && id == 0xa1491172u;
}

static u32 rd(struct card *card, u32 offset)
{
    return readl(card->bar + BAR_SHIFT + offset);
}

static void wr(struct card *card, u32 offset, u32 word)
{
    writel(word, card->bar + BAR_SHIFT + offset);
}

/* The x1 HIP exposes a fixed 32-bit non-prefetchable memory BAR. Linux
 * can retain the previous allocation when an SRAM load clears BAR0.
 * Refuse MMIO until both views agree. Keep identity-only checks for
 * stopping bus mastering, which must remain possible without BAR access. */
static bool live_mapping(struct pci_dev *pdev)
{
    u32 bar;

    return live_ids(pdev) &&
        !pci_read_config_dword(pdev, PCI_BASE_ADDRESS_0, &bar) &&
        bar && !(bar & 0xfff) && bar == pci_bus_address(pdev, 0);
}

/* Recheck on each delayed poll. No host implementation can make device
 * replacement atomic with an MMIO access. Exclude resets and hot removal
 * throughout a reservation, including while the module is parked. */
static u32 checked_poll(struct card *card, void __iomem *addr)
{
    return live_mapping(card->pdev) ? readl(addr) : U32_MAX;
}

static int clear_master_checked(struct card *card)
{
    u16 command_word;

    if (!live_ids(card->pdev))
        return -ENODEV;
    pci_clear_master(card->pdev);
    if (pci_read_config_word(card->pdev, PCI_COMMAND, &command_word) ||
        command_word == U16_MAX || (command_word & PCI_COMMAND_MASTER))
        return -EIO;
    return 0;
}

static int restore_command(struct card *card)
{
    u16 command_word;

    if (!live_ids(card->pdev))
        return -ENODEV;
    pci_disable_device(card->pdev);
    if (!live_mapping(card->pdev) || pci_write_config_word(card->pdev, PCI_COMMAND, card->initial_command) ||
        pci_read_config_word(card->pdev, PCI_COMMAND, &command_word) ||
        command_word != card->initial_command) {
        dev_err(&card->pdev->dev, "M6 could not verify restoration of PCI_COMMAND\n");
        return -EIO;
    }
    return 0;
}

static void quarantine(struct card *card)
{
    if (card->quarantined)
        return;
    if (live_ids(card->pdev) && clear_master_checked(card))
        dev_err(&card->pdev->dev, "HawkEye cannot confirm bus mastering stopped\n");
    card->quarantined = true;
    /* Posted DMA may still reference these allocations. Retain them. */
    pci_dev_get(card->pdev);
    __module_get(THIS_MODULE);
    dev_err(&card->pdev->dev, "M6 quarantined; coherent DMA retained for cold recovery\n");
}

static int health(struct card *card, u32 *status)
{
    if (!live_mapping(card->pdev))
        return -ENODEV;
    *status = rd(card, HK_M6_REG_STATUS);
    if ((*status & ~(HK_M6_STATUS_COMMAND_BUSY | HK_M6_STATUS_REPLY_VALID)) ||
        rd(card, HK_M6_REG_ACTIVE_PERSONA) != PERSONA ||
        rd(card, HK_M6_REG_ACTIVE_STREAM) != STREAM)
        return -EPROTO;
    return 0;
}

static int command(struct card *card, enum hk_m6_op op, const struct hk_m6_descriptor *desc)
{
    u32 words[HK_M6_STAGE_WORDS], status, reply, id;
    u64 deadline = ktime_get_ns() + TIMEOUT_NS;
    int ret;

    if (!hk_m6_stage_words(op, desc, words))
        return -EPROTO;
    ret = health(card, &status);
    if (ret || status)
        return ret ?: -EPROTO;
    id = card->request == HK_M6_MAX_REQUEST_ID ? 1 : card->request + 1;
    card->request = id;
    for (unsigned int i = 0; i < HK_M6_STAGE_WORDS; i++)
        wr(card, HK_M6_REG_STAGE_SLOT + i * HK_M6_REG_STRIDE, words[i]);
    if (!live_mapping(card->pdev))
        return -ENODEV;
    if (op == HK_M6_OP_RESERVE_UPLOAD)
        card->dma_used = true;
    wr(card, HK_M6_REG_GO, hk_m6_go(id, op));
    for (;;) {
        ret = health(card, &status);
        if (ret)
            return ret;
        if (status == HK_M6_STATUS_REPLY_VALID)
            break;
        if (ktime_get_ns() >= deadline)
            return -ETIMEDOUT;
        usleep_range(10, 30);
    }
    reply = rd(card, HK_M6_REG_REPLY);
    if (!hk_m6_reply_for(reply, id) ||
        ((reply & 0xffu) == HK_M6_REPLY_OK && op == HK_M6_OP_RESERVE_UPLOAD &&
         rd(card, HK_M6_REG_REPLY_SLOT) != desc->owner.slot))
        return -EPROTO;
    wr(card, HK_M6_REG_REPLY_POP, id);
    do {
        ret = health(card, &status);
        if (ret)
            return ret;
        if (!status)
            break;
        if (ktime_get_ns() >= deadline)
            return -ETIMEDOUT;
        usleep_range(10, 30);
    } while (true);
    if ((reply & 0xffu) == HK_M6_REPLY_OK)
        return 0;
    return (reply & 0xffu) == HK_M6_REPLY_RETRY ? -EAGAIN : -EPROTO;
}

static struct hk_m6_owner owner_for(u32 seq)
{
    return (struct hk_m6_owner){ seq % HK_M6_SLOTS, PERSONA, STREAM, seq };
}

static int queue_frame(struct card *card, const struct m6_buffer *msg)
{
    struct hk_m6_descriptor desc = { .owner = owner_for(msg->sequence) };
    struct slot *slot = &card->slots[desc.owner.slot];
    u32 status, drain, padded;
    int ret;

    if (msg->sequence != card->sent || !hk_m6_owner_valid(desc.owner) ||
        msg->bytes < HK_M6_MIN_INPUT || msg->bytes > M6_INPUT_BYTES)
        return -EINVAL;
    ret = health(card, &status);
    if (ret || status)
        return ret ?: -EPROTO;
    drain = rd(card, HK_M6_REG_DRAIN);
    if (drain & ~(HK_M6_DRAIN_COMPLETE & ~HK_M6_DRAIN_CLOSED))
        return -EPROTO;
    if (card->sent - card->retired == HK_M6_SLOTS || !(drain & HK_M6_DRAIN_UPLOAD_IDLE))
        return -EAGAIN;
    padded = hk_m6_marker_lines(msg->bytes) * HK_M6_LINE_BYTES;
    if (copy_from_user(slot->input.cpu, u64_to_user_ptr(msg->user_address), msg->bytes))
        return -EFAULT;
    memset((u8 *)slot->input.cpu + msg->bytes, 0, padded - msg->bytes);
    dma_wmb();
    desc.length = msg->bytes;
    desc.host_base = slot->input.addr;
    desc.host_span = padded;
    /* Faulting in user pages can block across the authorization cutoff. */
    if (expired())
        return -EACCES;
    if (!live_mapping(card->pdev))
        return -ENODEV;
    if (!card->sent)
        card->start = ktime_get_ns();
    ret = command(card, HK_M6_OP_RESERVE_UPLOAD, &desc);
    if (ret)
        return ret;
    slot->deadline = ktime_get_ns() + TIMEOUT_NS;
    slot->copying = false;
    card->sent++;
    return 0;
}

static int read_head(struct card *card, struct hk_m6_owner wanted, struct hk_m6_head *head)
{
    u32 status;
    int ret = health(card, &status);

    if (ret || status)
        return ret ?: -EPROTO;
    head->state = rd(card, HK_M6_REG_HEAD_STATE);
    if (head->state == HK_M6_HEAD_EMPTY)
        return -EAGAIN;
    if (head->state < HK_M6_HEAD_NEEDS_DEST || head->state > HK_M6_HEAD_ACK_READY)
        return -EPROTO;
    head->owner = (struct hk_m6_owner){ rd(card, HK_M6_REG_HEAD_SLOT),
        rd(card, HK_M6_REG_HEAD_PERSONA), rd(card, HK_M6_REG_HEAD_STREAM),
        rd(card, HK_M6_REG_HEAD_SEQUENCE) };
    head->length = rd(card, HK_M6_REG_HEAD_LENGTH);
    head->cookie = rd(card, HK_M6_REG_HEAD_COOKIE);
    head->marker_lines = rd(card, HK_M6_REG_HEAD_LINES);
    ret = health(card, &status);
    if (ret || status)
        return ret ?: -EPROTO;
    if (!hk_m6_owner_equal(head->owner, wanted) || head->cookie != wanted.sequence + 1 ||
        !head->length || head->length > M6_OUTPUT_BYTES ||
        head->marker_lines != hk_m6_marker_lines(head->length))
        return -EPROTO;
    return 0;
}

static int take_once(struct card *card, struct m6_buffer *msg)
{
    struct hk_m6_descriptor ack = { .owner = owner_for(msg->sequence) };
    struct slot *slot = &card->slots[ack.owner.slot];
    struct hk_m6_head head;
    __le32 *marker;
    u32 offset, observed;
    int ret = read_head(card, ack.owner, &head);

    if (ret)
        return ret;
    if (msg->bytes < head.length)
        return -ENOSPC;
    offset = head.marker_lines * HK_M6_LINE_BYTES;
    marker = (__le32 *)((u8 *)slot->output.cpu + offset);
    if (head.state == HK_M6_HEAD_NEEDS_DEST && !slot->copying) {
        slot->dest = (struct hk_m6_descriptor){ head.owner, head.length, slot->output.addr,
            offset + HK_M6_MARKER_BYTES, head.cookie };
        if (!hk_m6_dest_ready(&head, &slot->dest))
            return -EPROTO;
        WRITE_ONCE(*marker, 0);
        memset(marker + 1, GUARD, GUARD_BYTES);
        dma_wmb();
        ret = command(card, HK_M6_OP_SET_DEST, &slot->dest);
        if (ret)
            return ret;
        slot->copying = true;
        slot->deadline = ktime_get_ns() + TIMEOUT_NS;
        return -EAGAIN;
    }
    if (!slot->copying || !hk_m6_head_matches(&head, &slot->dest) ||
        head.state == HK_M6_HEAD_NEEDS_DEST)
        return -EPROTO;
    if (head.state != HK_M6_HEAD_ACK_READY)
        return -EAGAIN;
    observed = le32_to_cpu(READ_ONCE(*marker));
    if (!observed)
        return -EAGAIN;
    dma_rmb();
    ack.cookie = head.cookie;
    if (!hk_m6_ack_ready(&head, &slot->dest, &ack, slot->output.addr + offset, observed) ||
        memchr_inv(marker + 1, GUARD, GUARD_BYTES))
        return -EPROTO;
    if (msg->user_address && copy_to_user(u64_to_user_ptr(msg->user_address), slot->output.cpu, head.length))
        return -EFAULT;
    if (!live_mapping(card->pdev))
        return -ENODEV;
    ret = command(card, HK_M6_OP_ACK, &ack);
    if (ret)
        return ret == -EAGAIN ? -EPROTO : ret;
    msg->elapsed_ns = ktime_get_ns() - card->start;
    msg->bytes = head.length;
    msg->cookie = head.cookie;
    slot->copying = false;
    card->retired++;
    if (card->retired < card->sent)
        card->slots[card->retired % HK_M6_SLOTS].deadline = ktime_get_ns() + TIMEOUT_NS;
    return 0;
}

static int take_frame(struct card *card, struct m6_buffer *msg, bool nonblock)
{
    int ret;

    if (msg->sequence != card->retired || msg->sequence >= card->sent || !msg->bytes)
        return -EINVAL;
    for (;;) {
        ret = take_once(card, msg);
        if (ret != -EAGAIN)
            return ret;
        if (ktime_get_ns() >= card->slots[msg->sequence % HK_M6_SLOTS].deadline)
            return -ETIMEDOUT;
        if (nonblock)
            return -EAGAIN;
        usleep_range(15, 45);
    }
}

static int wait_idle(struct card *card, bool closed)
{
    u64 deadline = ktime_get_ns() + TIMEOUT_NS;
    u32 occupied, drain, status;
    int ret;

    do {
        ret = health(card, &status);
        if (ret)
            return ret;
        occupied = rd(card, HK_M6_REG_OCCUPIED);
        drain = rd(card, HK_M6_REG_DRAIN);
        if (status || (occupied & ~HK_M6_OCCUPIED_MASK) || (drain & ~HK_M6_DRAIN_COMPLETE))
            return ret ?: -EPROTO;
        if (!occupied && drain == (closed ? HK_M6_DRAIN_COMPLETE :
                                    HK_M6_DRAIN_COMPLETE & ~HK_M6_DRAIN_CLOSED))
            return 0;
        usleep_range(15, 45);
    } while (ktime_get_ns() < deadline);
    return -ETIMEDOUT;
}

static int park(struct card *card);
static int discard_pending(struct card *card);

static int info(struct card *card, void __user *user)
{
    struct m6_info msg = {
        .version = HK_M6_VERSION, .slots = HK_M6_SLOTS, .max_input = M6_INPUT_BYTES,
        .max_output = M6_OUTPUT_BYTES, .persona = PERSONA, .stream = STREAM,
        .accepted = card->sent, .completed = card->retired,
        .occupied = rd(card, HK_M6_REG_OCCUPIED), .drain = rd(card, HK_M6_REG_DRAIN),
    };
    u32 status;
    int ret = health(card, &status);

    if (ret || status)
        return ret ?: -EPROTO;
    memcpy(msg.base_id, M6_IMAGE_BASE_ID, sizeof(msg.base_id));
    memcpy(msg.sof_sha256, M6_SOF_SHA256, sizeof(msg.sof_sha256));
    return copy_to_user(user, &msg, sizeof(msg)) ? -EFAULT : 0;
}

static long stream_ioctl(struct file *file, unsigned int cmd, unsigned long arg)
{
    struct m6_buffer msg;
    void __user *user = (void __user *)arg;
    struct card *card;
    int ret;

    if (cmd == M6_QUEUE || cmd == M6_TAKE) {
        if (copy_from_user(&msg, user, sizeof(msg)))
            return -EFAULT;
        if (msg.reserved || msg.elapsed_ns || msg.cookie || !msg.user_address)
            return -EINVAL;
    }
    mutex_lock(&gate);
    card = endpoint;
    if (!card || card->owner != file)
        ret = -ENODEV;
    else if (card->quarantined)
        ret = -EIO;
    else if (!live_mapping(card->pdev))
        ret = -ENODEV;
    else if (cmd == M6_INFO)
        ret = info(card, user);
    else if (cmd == M6_CANCEL) {
        ret = discard_pending(card);
        if (!ret)
            ret = park(card);
        if (ret)
            quarantine(card);
    } else if (cmd == M6_PARK) {
        if (card->sent != card->retired)
            ret = -EBUSY;
        else {
            ret = park(card);
            if (ret)
                quarantine(card);
        }
    } else if (card->parked)
        ret = -ESHUTDOWN;
    else if (cmd == M6_QUEUE && expired())
        ret = -EACCES;
    else if (cmd == M6_QUEUE && card->sent >= SESSION_LIMIT)
        ret = -ENOSPC;
    else if (cmd == M6_QUEUE)
        ret = queue_frame(card, &msg);
    else if (cmd == M6_TAKE) {
        ret = take_frame(card, &msg, file->f_flags & O_NONBLOCK);
        if (!ret && copy_to_user(user, &msg, sizeof(msg))) {
            quarantine(card);
            ret = -EFAULT;
        }
    } else
        ret = -ENOTTY;
    if (card && card->owner == file && (ret == -ETIMEDOUT || ret == -EPROTO || ret == -ENODEV))
        quarantine(card);
    mutex_unlock(&gate);
    return ret;
}

// The only mailbox requests are read-only identity and startup CSRs.
#include <linux/iopoll.h>
static int csr_read(struct card *card, u8 address, u32 *value)
{
    void __iomem *flags = card->bar + 0x818;
    u32 f, ack;
    if (checked_poll(card, flags) != 1)
        return -EBUSY;
    writel(address, card->bar + 0x810);
    if (read_poll_timeout(checked_poll, f, f & 10, 20, 100000, false, card, flags) || (f & 8))
        return -EIO;
    *value = readl(card->bar + 0x820);
    writel(1, card->bar + 0x828);
    if (read_poll_timeout(checked_poll, ack, ack == 1 || ack == U32_MAX,
                          20, 100000, false, card, flags) || ack != 1 || (f & 4))
        return -EPROTO;
    return 0;
}
static int boot_status(struct card *card, u32 *s, u32 *d)
{
    u32 sig, gen, persona, hbs;
    if (readl(card->bar) != 0x48454e44 || readl(card->bar+0x800) != 0x48434d31 ||
        rd(card,0x8e8) != M6_TOKEN_LO || rd(card,0x8f0) != M6_TOKEN_HI)
        return -ENODEV;
    if (csr_read(card,0x6c,&hbs) || hbs != 0x48425331 ||
        csr_read(card,0x6d,s) || csr_read(card,0x6e,d))
        return -EPROTO;
    if ((*s & 0xffff) != 0x08fb || *d || (*s >> 16) < 430 || (*s >> 16) > 9005) {
        dev_err(&card->pdev->dev, "HBS1 status=%08x detail=%08x\n", *s, *d);
        return -EIO;
    }
    if (csr_read(card,0,&sig) || sig != 0x48534331 || csr_read(card,1,&gen) ||
        gen != 1 || csr_read(card,2,&persona) || persona != 4)
        return -ENODEV;
    return 0;
}
/* BAR_SHIFT maps these M6 offsets to physical BAR0 0x9f8. */
#define M6_ARM_OFFSET   0x8f8u
#define M6_ARM_READY    0x41524d01u
#define M6_ARM_PENDING  0x41524d02u
#define M6_ARM_ACTIVE   0x41524d06u
#define M6_ARM_ONCE     0x41524d31u

#define M6_RUNNING    0x41524d26u
#define M6_PARK_ACK   0x41524d36u
#define M6_PARKED     0x41524d56u
#define M6_CAN_WAKE   0x41524d76u
#define M6_REQ_PARK   0x5041524bu
#define M6_REQ_WAKE   0x57414b45u

static int identity(struct card *card, u32 expected)
{
    u32 status, drain, boot, detail;

    u32 id;
    u16 command;
    bool active = expected != M6_ARM_READY;

    if (!live_mapping(card->pdev) || pci_read_config_dword(card->pdev, PCI_VENDOR_ID, &id) ||
        id != 0xa1491172u || card->pdev->vendor != 0x1172 || card->pdev->device != 0xa149 ||
        pci_read_config_word(card->pdev, PCI_COMMAND, &command) ||
        (command & (PCI_COMMAND_IO | PCI_COMMAND_MEMORY | PCI_COMMAND_MASTER)) != PCI_COMMAND_MEMORY)
        return -ENODEV;
    if (boot_status(card, &boot, &detail) || (card->boot && card->boot != boot))
        return -EIO;
    if (readl(card->bar) != 0x48454e44u || readl(card->bar + 0x800) != 0x48434d31u ||
        !hk_m6_supports_abi(rd(card, HK_M6_REG_MAGIC), rd(card, HK_M6_REG_VERSION),
                            rd(card, HK_M6_REG_SLOTS)) ||
        rd(card, 0x8e8) != M6_TOKEN_LO || rd(card, 0x8f0) != M6_TOKEN_HI)
        return -ENODEV;
    drain = rd(card, HK_M6_REG_DRAIN);
    if (health(card, &status) || status || rd(card, HK_M6_REG_OCCUPIED) ||
        rd(card, HK_M6_REG_HEAD_STATE) != HK_M6_HEAD_EMPTY ||
        (drain & ~HK_M6_DRAIN_COMPLETE) ||
        !!(drain & HK_M6_DRAIN_CLOSED) == active ||
        rd(card, M6_ARM_OFFSET) != expected ||
        (expected == M6_PARKED && drain != (HK_M6_DRAIN_COMPLETE & ~HK_M6_DRAIN_CLOSED)))
        return -EBUSY;
    card->boot = boot;
    return 0;
}

/* Called only on first open with gate held. Probe and status stay passive.
 * A timeout or a lost response must not cause a second write. */
static int arm_on_open(struct card *card)
{
    u32 state;
    int ret;

    if (card->arm_attempted)
        return -EBUSY;
    ret = identity(card, M6_ARM_READY);
    if (ret)
        return ret;
    card->arm_attempted = true;
    wr(card, M6_ARM_OFFSET, M6_ARM_ONCE);
    ret = read_poll_timeout(checked_poll, state,
                            state != M6_ARM_PENDING && state != M6_ARM_READY,
                            20, 100000, false, card, card->bar + BAR_SHIFT + M6_ARM_OFFSET);
    if (ret)
        return ret;
    if (state != M6_ARM_ACTIVE)
        return -EIO;
    return identity(card, M6_ARM_ACTIVE);
}

static bool native_gen3x1(struct pci_dev *pdev)
{
    u16 link;
    u32 caps;

    return !pcie_capability_read_dword(pdev, PCI_EXP_LNKCAP, &caps) &&
           (caps & PCI_EXP_LNKCAP_SLS) == PCI_EXP_LNKCAP_SLS_8_0GB &&
           ((caps & PCI_EXP_LNKCAP_MLW) >> 4) == 1 &&
           !pcie_capability_read_word(pdev, PCI_EXP_LNKSTA, &link) &&
           (link & PCI_EXP_LNKSTA_CLS) == PCI_EXP_LNKSTA_CLS_8_0GB &&
           (link & PCI_EXP_LNKSTA_NLW) == PCI_EXP_LNKSTA_NLW_X1;
}

static int wait_state(struct card *card, u32 expected)
{
    u32 word;
    int ret = read_poll_timeout(checked_poll, word,
                                word == expected || word == U32_MAX || (word & 8),
                                20, 100000, false, card, card->bar + BAR_SHIFT + M6_ARM_OFFSET);

    return ret ?: (word == expected ? 0 : -EIO);
}

/* No user-space pointer is retained. The kernel owns the six DMA slots.
 * On process loss, consume outstanding results in sequence into those slots.
 * An unproven retirement is terminal, even if a later open would succeed. */
static int discard_pending(struct card *card)
{
    while (card->retired != card->sent) {
        struct m6_buffer msg = { .sequence = card->retired, .bytes = M6_OUTPUT_BYTES };
        int ret;

        if (!live_mapping(card->pdev))
            return -ENODEV;
        ret = take_frame(card, &msg, false);
        if (ret)
            return ret;
    }
    return 0;
}

static int park(struct card *card)
{
    int ret;

    if (card->parked)
        return 0;
    if (!live_mapping(card->pdev) || card->sent != card->retired)
        return -EIO;
    ret = wait_idle(card, false);
    if (ret || rd(card, HK_M6_REG_HEAD_STATE) != HK_M6_HEAD_EMPTY ||
        rd(card, M6_ARM_OFFSET) != M6_RUNNING)
        return ret ?: -EPROTO;
    wr(card, M6_ARM_OFFSET, M6_REQ_PARK);
    ret = wait_state(card, M6_PARK_ACK);
    if (ret || !live_mapping(card->pdev) || clear_master_checked(card))
        return ret ?: -EIO;
    ret = wait_state(card, M6_PARKED);
    if (ret || identity(card, M6_PARKED))
        return ret ?: -EIO;
    /* No user payload survives in host buffers between file owners. */
    for (unsigned int i = 0; i < HK_M6_SLOTS; i++) {
        struct slot *s = &card->slots[i];

        memzero_explicit(s->input.cpu, s->input.bytes);
        memzero_explicit(s->output.cpu, s->output.bytes);
        memset(&s->dest, 0, sizeof(s->dest));
        s->copying = false;
        s->deadline = 0;
    }
    card->parked = true;
    return 0;
}

static int acquire(struct card *card)
{
    u16 command;
    int ret;

    if (!live_mapping(card->pdev) || !native_gen3x1(card->pdev))
        return -ENODEV;
    if (card->sent != card->retired)
        return -EPROTO;
    ret = card->parked ? identity(card, M6_PARKED) : arm_on_open(card);
    if (ret || !live_mapping(card->pdev))
        return ret ?: -ENODEV;
    pci_set_master(card->pdev);
    if (pci_read_config_word(card->pdev, PCI_COMMAND, &command) ||
        (command & (PCI_COMMAND_IO | PCI_COMMAND_MEMORY | PCI_COMMAND_MASTER)) !=
                    (PCI_COMMAND_MEMORY | PCI_COMMAND_MASTER))
        return -EIO;
    if (card->parked) {
        ret = wait_state(card, M6_CAN_WAKE);
        if (ret || !live_mapping(card->pdev))
            return ret ?: -ENODEV;
        wr(card, M6_ARM_OFFSET, M6_REQ_WAKE);
    }
    ret = wait_state(card, M6_RUNNING);
    if (ret || wait_idle(card, false))
        return ret ?: -EIO;
    card->parked = false;
    return 0;
}

static int m6_stream_open(struct inode *inode, struct file *file)
{
    struct card *card;
    int ret;

    mutex_lock(&gate);
    card = endpoint;
    if (!card)
        ret = -ENODEV;
    else if (card->quarantined)
        ret = -EIO;
    else if (card->owner)
        ret = -EBUSY;
    else if (expired())
        ret = -EACCES;
    else if (card->sent >= SESSION_LIMIT)
        ret = -ENOSPC;
    else {
        ret = acquire(card);
        if (!ret)
            ret = nonseekable_open(inode, file);
        if (ret) {
            if (card->arm_attempted)
                quarantine(card);
        } else {
            card->owner = file;
            card->opens++;
        }
    }
    mutex_unlock(&gate);
    return ret;
}

static int stream_release(struct inode *inode, struct file *file)
{
    struct card *card;

    mutex_lock(&gate);
    card = endpoint;
    if (card && card->owner == file) {
        if (!card->quarantined && (discard_pending(card) || park(card)))
            quarantine(card);
        card->owner = NULL;
    }
    mutex_unlock(&gate);
    return 0;
}

/* One consistent diagnostic snapshot. Reading it never acquires the stream. */
static int card_state(char *buf, const struct kernel_param *param)
{
    struct card *c;
    u32 s, detail;
    int ret = -ENODEV;

    mutex_lock(&gate);
    c = endpoint;
    if (!c)
        goto out;
    if (c->quarantined) {
        ret = scnprintf(buf, PAGE_SIZE, "state=quarantined\n");
        goto out;
    }
    if (!live_mapping(c->pdev) || !native_gen3x1(c->pdev))
        goto out;
    s = c->boot;
    if (!c->owner && (boot_status(c, &s, &detail) || s != c->boot)) {
        ret = -EIO;
        goto out;
    }
    ret = scnprintf(buf, PAGE_SIZE,
        "state=%s abi=1 boot=%08x token=%08x%08x flags=%x occupied=%x drain=%x head=%x arm=%08x "
        "accepted=%u completed=%u opens=%u limit=%u expires=%lu image=%s sof=%s\n",
        c->owner ? "busy" : (c->parked ? "idle" : "ready"), s, rd(c,0x8f0), rd(c,0x8e8),
        rd(c,HK_M6_REG_STATUS), rd(c,HK_M6_REG_OCCUPIED), rd(c,HK_M6_REG_DRAIN),
        rd(c,HK_M6_REG_HEAD_STATE), rd(c,M6_ARM_OFFSET), c->sent, c->retired,
        c->opens, SESSION_LIMIT, effective_expiry(), M6_IMAGE_BASE_ID, M6_SOF_SHA256);
out:
    mutex_unlock(&gate);
    return ret;
}

static const struct kernel_param_ops status_ops = { .get = card_state };
module_param_cb(status, &status_ops, NULL, 0444);

static const struct file_operations stream_ops = {
    .owner = THIS_MODULE, .open = m6_stream_open, .release = stream_release,
    .unlocked_ioctl = stream_ioctl, .compat_ioctl = compat_ptr_ioctl,
};

static struct miscdevice stream_dev = {
    .minor = MISC_DYNAMIC_MINOR, .name = "hawkeye0", .fops = &stream_ops, .mode = 0600,
};

static void free_dma(struct card *card)
{
    for (unsigned int i = 0; i < HK_M6_SLOTS; i++) {
        struct slot *slot = &card->slots[i];

        if (slot->input.cpu)
            dma_free_coherent(&card->pdev->dev, slot->input.bytes, slot->input.cpu, slot->input.addr);
        if (slot->output.cpu)
            dma_free_coherent(&card->pdev->dev, slot->output.bytes, slot->output.cpu, slot->output.addr);
    }
}

static int allocate_dma(struct card *card)
{
    struct dma_area *areas[2 * HK_M6_SLOTS];

    for (unsigned int i = 0; i < HK_M6_SLOTS; i++) {
        areas[2 * i] = &card->slots[i].input;
        areas[2 * i + 1] = &card->slots[i].output;
    }
    for (unsigned int i = 0; i < ARRAY_SIZE(areas); i++) {
        struct dma_area *area = areas[i];
        u64 end;

        area->bytes = i % 2 ? M6_OUTPUT_AREA_BYTES : M6_INPUT_BYTES;
        area->cpu = dma_alloc_coherent(&card->pdev->dev, area->bytes, &area->addr, GFP_KERNEL);
        if (!area->cpu)
            return -ENOMEM;
        if (!hk_m6_host_span_valid(area->addr, area->bytes, area->bytes) ||
            (u64)area->bytes > U64_MAX - area->addr)
            return -EADDRNOTAVAIL;
        end = (u64)area->addr + area->bytes;
        for (unsigned int j = 0; j < i; j++)
            if (area->addr < (u64)areas[j]->addr + areas[j]->bytes && areas[j]->addr < end)
                return -EADDRINUSE;
    }
    return 0;
}

static int claim(struct pci_dev *pdev)
{
    struct pci_dev *root = pci_upstream_bridge(pdev);
    struct card *card;
    int ret;

    if (!live_mapping(pdev) || !root || strcmp(pci_name(root), ROOT_PORT) || root->vendor != 0x8086 || root->device != 0x1905 ||
        !pci_resource_start(pdev, 0) || pci_resource_len(pdev, 0) != SZ_4K ||
        !(pci_resource_flags(pdev, 0) & IORESOURCE_MEM) ||
        !native_gen3x1(pdev) ||
        pcie_get_mps(pdev) < 128 || pcie_get_readrq(pdev) < 256)
        return -ENODEV;
    card = kzalloc(sizeof(*card), GFP_KERNEL);
    if (!card)
        return -ENOMEM;
    card->pdev = pdev;
    if (pci_read_config_word(pdev, PCI_COMMAND, &card->initial_command) || card->initial_command == U16_MAX ||
        card->initial_command & (PCI_COMMAND_IO | PCI_COMMAND_MEMORY | PCI_COMMAND_MASTER)) {
        ret = -EBUSY;
        goto free_card;
    }
    ret = pci_enable_device_mem(pdev);
    if (ret)
        goto free_card;
    ret = pci_request_region(pdev, 0, "hawkeye");
    if (ret)
        goto disable;
    card->bar = pci_iomap(pdev, 0, SZ_4K);
    if (!card->bar) {
        ret = -ENOMEM;
        goto release_bar;
    }
    ret = identity(card, M6_ARM_READY);
    if (!ret)
        ret = dma_set_mask_and_coherent(&pdev->dev, DMA_BIT_MASK(64));
    if (!ret)
        ret = allocate_dma(card);
    if (ret) {
        dev_err(&pdev->dev, "M6 identity or DMA admission failed: %d\n", ret);
        goto release_dma;
    }
    mutex_lock(&gate);
    if (endpoint) {
        mutex_unlock(&gate);
        ret = -EBUSY;
        goto release_dma;
    }
    endpoint = card;
    pci_set_drvdata(pdev, card);
    mutex_unlock(&gate);
    return 0;

release_dma:
    free_dma(card);
    pci_iounmap(pdev, card->bar);
release_bar:
    pci_release_region(pdev, 0);
disable:
    if (restore_command(card))
        ret = -EIO;
free_card:
    kfree(card);
    return ret;
}

static int stream_probe(struct pci_dev *pdev, const struct pci_device_id *id)
{
    if (strcmp(pci_name(pdev), ENDPOINT))
        return -ENODEV;
    probe_result = claim(pdev);
    return probe_result;
}

static void stream_remove(struct pci_dev *pdev)
{
    struct card *card = pci_get_drvdata(pdev);

    mutex_lock(&gate);
    endpoint = NULL;
    if ((card->owner || card->dma_used) && !card->parked)
        quarantine(card);
    /* After loss of identity, only release host mappings. A quarantined
     * device must never have its command register restored automatically. */
    if (!card->quarantined && (!live_mapping(pdev) || clear_master_checked(card) ||
                                restore_command(card))) {
        dev_err(&pdev->dev, "HawkEye removal could not confirm PCI restoration\n");
        if (card->dma_used)
            quarantine(card);
    }
    pci_iounmap(pdev, card->bar);
    pci_release_region(pdev, 0);
    pci_set_drvdata(pdev, NULL);
    if (!card->quarantined) {
        free_dma(card);
        kfree(card);
    }
    mutex_unlock(&gate);
}

static const struct pci_device_id ids[] = { { PCI_DEVICE(0x1172, 0xa149) }, {} };
MODULE_DEVICE_TABLE(pci, ids);

static struct pci_driver stream_driver = {
    .name = "hawkeye", .id_table = ids, .probe = stream_probe, .remove = stream_remove,
    .driver = { .probe_type = PROBE_FORCE_SYNCHRONOUS, .suppress_bind_attrs = true },
};


static int __init hawkeye_init(void)
{
    int ret;
    u64 now = ktime_get_real_seconds();

    if (!image || !sof || strcmp(image, M6_IMAGE_BASE_ID) || strcmp(sof, M6_SOF_SHA256) ||
        !valid_until || valid_until <= now || valid_until - now > U64_MAX - ktime_get_boottime_seconds())
        return -EACCES;
    boot_deadline = ktime_get_boottime_seconds() + (valid_until - now);
    ret = pci_register_driver(&stream_driver);
    if (ret)
        return ret;
    ret = endpoint ? misc_register(&stream_dev) : probe_result;
    if (ret)
        pci_unregister_driver(&stream_driver);
    return ret;
}

static void __exit hawkeye_exit(void)
{
    misc_deregister(&stream_dev);
    pci_unregister_driver(&stream_driver);
}

module_init(hawkeye_init);
module_exit(hawkeye_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("HawkEye Trial 111 V11 PCIe video beta");
MODULE_VERSION("0.1.0-beta.2");
MODULE_INFO(hawkeye_image_base_id, M6_IMAGE_BASE_ID);
MODULE_INFO(hawkeye_sof_sha256, M6_SOF_SHA256);
MODULE_INFO(hawkeye_fabric_token, M6_TOKEN_HEX);
MODULE_INFO(hawkeye_timing, "V11_BETA_DIAGNOSTIC");
