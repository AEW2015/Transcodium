/* HawkEye private M6 control ABI v1. */
#ifndef HAWKEYE_M6_ABI_H
#define HAWKEYE_M6_ABI_H

#ifdef __KERNEL__
#include <linux/types.h>
#include <linux/limits.h>
#define UINT32_C(v) v##U
#define UINT64_MAX U64_MAX
#else
#include <stdbool.h>
#include <stdint.h>
#endif

#define HK_M6_MAGIC             UINT32_C(0x484b4d36)
#define HK_M6_VERSION           UINT32_C(0x00010000)
#define HK_M6_SLOTS             UINT32_C(6)
#define HK_M6_OCCUPIED_MASK     UINT32_C(0x3f)
#define HK_M6_MAX_REQUEST_ID    UINT32_C(0x00ffffff)
#define HK_M6_LAST_SEQUENCE     UINT32_C(0xffffffe0)
#define HK_M6_MIN_INPUT         UINT32_C(36)
#define HK_M6_MAX_INPUT         UINT32_C(0x003fff80)
#define HK_M6_MAX_OUTPUT        UINT32_C(0x004c0000)
#define HK_M6_LINE_BYTES        UINT32_C(32)
#define HK_M6_MARKER_BYTES      UINT32_C(4)
#define HK_M6_PACKET_WINDOW     UINT32_C(0x00400000)
#define HK_M6_SCRATCH_WINDOW    UINT32_C(0x00400000)
#define HK_M6_SCRATCH_UV_OFFSET UINT32_C(2073600)
#define HK_M6_LANE_STRIDE       UINT32_C(0x04000000)
#define HK_M6_BANK_RANGE        UINT32_C(0x07000000)
#define HK_M6_REG_STRIDE        UINT32_C(8)
#define HK_M6_STAGE_WORDS       UINT32_C(9)

enum hk_m6_reg {
    HK_M6_REG_MAGIC          = 0x800,
    HK_M6_REG_VERSION        = 0x808,
    HK_M6_REG_SLOTS          = 0x810,
    HK_M6_REG_STATUS         = 0x818,
    HK_M6_REG_OCCUPIED       = 0x820,
    HK_M6_REG_DRAIN          = 0x828,
    HK_M6_REG_HEAD_STATE     = 0x830,
    HK_M6_REG_HEAD_SLOT      = 0x838,
    HK_M6_REG_HEAD_PERSONA   = 0x840,
    HK_M6_REG_HEAD_STREAM    = 0x848,
    HK_M6_REG_HEAD_SEQUENCE  = 0x850,
    HK_M6_REG_HEAD_LENGTH    = 0x858,
    HK_M6_REG_HEAD_COOKIE    = 0x860,
    HK_M6_REG_HEAD_LINES     = 0x868,
    HK_M6_REG_STAGE_SLOT     = 0x870,
    HK_M6_REG_STAGE_PERSONA  = 0x878,
    HK_M6_REG_STAGE_STREAM   = 0x880,
    HK_M6_REG_STAGE_SEQUENCE = 0x888,
    HK_M6_REG_STAGE_LENGTH   = 0x890,
    HK_M6_REG_STAGE_HOST_LO  = 0x898,
    HK_M6_REG_STAGE_HOST_HI  = 0x8a0,
    HK_M6_REG_STAGE_SPAN     = 0x8a8,
    HK_M6_REG_STAGE_COOKIE   = 0x8b0,
    HK_M6_REG_GO             = 0x8b8,
    HK_M6_REG_REPLY          = 0x8c0,
    HK_M6_REG_REPLY_SLOT     = 0x8c8,
    HK_M6_REG_REPLY_POP      = 0x8d0,
    HK_M6_REG_ACTIVE_PERSONA = 0x8d8,
    HK_M6_REG_ACTIVE_STREAM  = 0x8e0,
};

enum hk_m6_status_bit {
    HK_M6_STATUS_COMMAND_BUSY = 1u << 0,
    HK_M6_STATUS_REPLY_VALID   = 1u << 1,
    HK_M6_STATUS_FAULT         = 1u << 2,
};

enum hk_m6_drain_bit {
    HK_M6_DRAIN_CLOSED      = 1u << 0,
    HK_M6_DRAIN_CODEC_IDLE  = 1u << 1,
    HK_M6_DRAIN_UPLOAD_IDLE = 1u << 2,
    HK_M6_DRAIN_COPY_IDLE   = 1u << 3,
    HK_M6_DRAIN_MEMORY_IDLE = 1u << 4,
    HK_M6_DRAIN_QUARANTINED = 1u << 5,
};

#define HK_M6_DRAIN_COMPLETE (HK_M6_DRAIN_CLOSED | HK_M6_DRAIN_CODEC_IDLE | \
                              HK_M6_DRAIN_UPLOAD_IDLE | HK_M6_DRAIN_COPY_IDLE | \
                              HK_M6_DRAIN_MEMORY_IDLE)

enum hk_m6_head_state {
    HK_M6_HEAD_EMPTY      = 0,
    HK_M6_HEAD_NEEDS_DEST = 1,
    HK_M6_HEAD_COPYING    = 2,
    HK_M6_HEAD_ACK_READY  = 3,
    HK_M6_HEAD_RELEASING  = 4,
};

enum hk_m6_op {
    HK_M6_OP_RESERVE_UPLOAD = 1,
    HK_M6_OP_SET_DEST       = 2,
    HK_M6_OP_ACK            = 3,
    HK_M6_OP_CLOSE          = 4,
};

enum hk_m6_reply_status {
    HK_M6_REPLY_OK        = 0,
    HK_M6_REPLY_BAD_SHAPE = 1,
    HK_M6_REPLY_RETRY     = 2,
    HK_M6_REPLY_STALE     = 3,
    HK_M6_REPLY_FAULT     = 4,
};

/* Decoded in-memory values. Serialize the staged dwords explicitly. */
struct hk_m6_owner {
    uint32_t slot, persona, stream, sequence;
};

struct hk_m6_descriptor {
    struct hk_m6_owner owner;
    uint32_t length;
    uint64_t host_base;
    uint32_t host_span, cookie;
};

struct hk_m6_head {
    enum hk_m6_head_state state;
    struct hk_m6_owner owner;
    uint32_t length, cookie, marker_lines;
};

struct hk_m6_slot_layout {
    uint32_t packet, scratch_y, scratch_uv, encoded;
};

static inline bool hk_m6_supports_abi(uint32_t magic, uint32_t version, uint32_t slots)
{
    return magic == HK_M6_MAGIC && version == HK_M6_VERSION && slots == HK_M6_SLOTS;
}

static inline uint32_t hk_m6_go(uint32_t request_id, enum hk_m6_op opcode)
{
    if (!request_id || request_id > HK_M6_MAX_REQUEST_ID ||
        opcode < HK_M6_OP_RESERVE_UPLOAD || opcode > HK_M6_OP_CLOSE)
        return 0;
    return (request_id << 8) | (uint32_t)opcode;
}

static inline bool hk_m6_reply_for(uint32_t reply, uint32_t request_id)
{
    return request_id != 0 && (reply >> 8) == request_id && (reply & 0xffu) <= HK_M6_REPLY_FAULT;
}

static inline bool hk_m6_owner_equal(struct hk_m6_owner a, struct hk_m6_owner b)
{
    return a.slot == b.slot && a.persona == b.persona && a.stream == b.stream &&
           a.sequence == b.sequence;
}

static inline bool hk_m6_owner_valid(struct hk_m6_owner owner)
{
    return owner.sequence <= HK_M6_LAST_SEQUENCE && owner.slot == owner.sequence % HK_M6_SLOTS;
}

static inline bool hk_m6_slot_layout(uint32_t slot, struct hk_m6_slot_layout *layout)
{
    static const uint32_t packet[] = {0x00000000u, 0x00400000u, 0x02000000u};
    static const uint32_t scratch_y[] = {0x00800000u, 0x00c00000u, 0x02400000u};
    static const uint32_t encoded[] = {0x01000000u, 0x01500000u, 0x01a00000u};
    uint32_t offset;

    if (slot >= HK_M6_SLOTS)
        return false;
    offset = (slot & 1u) * HK_M6_LANE_STRIDE;
    *layout = (struct hk_m6_slot_layout){
        packet[slot / 2] + offset, scratch_y[slot / 2] + offset,
        scratch_y[slot / 2] + offset + HK_M6_SCRATCH_UV_OFFSET, encoded[slot / 2] + offset,
    };
    return true;
}

static inline uint32_t hk_m6_marker_lines(uint32_t length)
{
    return length / HK_M6_LINE_BYTES + (length % HK_M6_LINE_BYTES != 0);
}

static inline bool hk_m6_host_span_valid(uint64_t base, uint32_t span, uint64_t needed)
{
    return base && !(base % HK_M6_LINE_BYTES) && span && span >= needed &&
           span - UINT32_C(1) <= UINT64_MAX - base;
}

static inline bool hk_m6_descriptor_valid(enum hk_m6_op opcode, const struct hk_m6_descriptor *desc)
{
    uint64_t padded = (uint64_t)hk_m6_marker_lines(desc->length) * HK_M6_LINE_BYTES;

    if (opcode == HK_M6_OP_CLOSE)
        return hk_m6_owner_equal(desc->owner, (struct hk_m6_owner){0}) && !desc->length &&
               !desc->host_base && !desc->host_span && !desc->cookie;
    if (!hk_m6_owner_valid(desc->owner))
        return false;
    switch (opcode) {
    case HK_M6_OP_RESERVE_UPLOAD:
        return desc->length >= HK_M6_MIN_INPUT && desc->length <= HK_M6_MAX_INPUT && !desc->cookie &&
               hk_m6_host_span_valid(desc->host_base, desc->host_span, padded) &&
               padded <= UINT64_MAX - desc->host_base;
    case HK_M6_OP_SET_DEST:
        return desc->length && desc->length <= HK_M6_MAX_OUTPUT && desc->cookie &&
               hk_m6_host_span_valid(desc->host_base, desc->host_span, padded + HK_M6_MARKER_BYTES);
    case HK_M6_OP_ACK:
        return !desc->length && !desc->host_base && !desc->host_span && desc->cookie;
    default:
        return false;
    }
}

static inline bool hk_m6_stage_words(enum hk_m6_op opcode, const struct hk_m6_descriptor *desc,
                                    uint32_t words[HK_M6_STAGE_WORDS])
{
    if (!hk_m6_descriptor_valid(opcode, desc))
        return false;
    words[0] = desc->owner.slot;
    words[1] = desc->owner.persona;
    words[2] = desc->owner.stream;
    words[3] = desc->owner.sequence;
    words[4] = desc->length;
    words[5] = (uint32_t)desc->host_base;
    words[6] = (uint32_t)(desc->host_base >> 32);
    words[7] = desc->host_span;
    words[8] = desc->cookie;
    return true;
}

static inline bool hk_m6_head_matches(const struct hk_m6_head *head,
                                      const struct hk_m6_descriptor *dest)
{
    return hk_m6_descriptor_valid(HK_M6_OP_SET_DEST, dest) &&
           hk_m6_owner_equal(head->owner, dest->owner) && head->length == dest->length &&
           head->cookie == dest->cookie && head->marker_lines == hk_m6_marker_lines(head->length);
}

static inline bool hk_m6_dest_ready(const struct hk_m6_head *head,
                                   const struct hk_m6_descriptor *dest)
{
    return head->state == HK_M6_HEAD_NEEDS_DEST && hk_m6_head_matches(head, dest);
}

static inline bool hk_m6_ack_ready(const struct hk_m6_head *head, const struct hk_m6_descriptor *dest,
                                  const struct hk_m6_descriptor *ack, uint64_t marker_address,
                                  uint32_t marker_value)
{
    return head->state == HK_M6_HEAD_ACK_READY && hk_m6_head_matches(head, dest) &&
           hk_m6_descriptor_valid(HK_M6_OP_ACK, ack) && hk_m6_owner_equal(head->owner, ack->owner) &&
           ack->cookie == head->cookie && marker_value == head->cookie &&
           marker_address == dest->host_base + (uint64_t)head->marker_lines * HK_M6_LINE_BYTES;
}

static inline bool hk_m6_drained(uint32_t occupied, uint32_t drain)
{
    return occupied == 0 && drain == HK_M6_DRAIN_COMPLETE;
}

#endif
