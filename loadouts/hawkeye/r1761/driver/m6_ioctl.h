/* SPDX-License-Identifier: GPL-2.0-only WITH Linux-syscall-note */
#ifndef HAWKEYE_M6_IOCTL_H
#define HAWKEYE_M6_IOCTL_H

#include <linux/ioctl.h>
#include <linux/types.h>

#define M6_NODE "/dev/hawkeye0"
#define M6_INPUT_BYTES 0x200000u
#define M6_OUTPUT_AREA_BYTES 0x80000u
#define M6_OUTPUT_BYTES (M6_OUTPUT_AREA_BYTES - 32u)

struct m6_info {
    __u32 version, slots, max_input, max_output;
    __u32 persona, stream, accepted, completed;
    __u32 occupied, drain;
    char base_id[64];
    char sof_sha256[64];
};

struct m6_buffer {
    __aligned_u64 user_address;
    __aligned_u64 elapsed_ns;
    __u32 sequence, bytes, cookie, reserved;
};

#define M6_INFO   _IOR('M', 0x60, struct m6_info)
#define M6_QUEUE  _IOW('M', 0x61, struct m6_buffer)
#define M6_TAKE   _IOWR('M', 0x62, struct m6_buffer)
/* 0x63 and 0x64 were terminal operations on the single-use prototype. */
#define M6_PARK _IO('M', 0x65)
#define M6_CANCEL _IO('M', 0x66)

#endif
