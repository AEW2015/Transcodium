/* SPDX-License-Identifier: GPL-2.0 WITH Linux-syscall-note */
#ifndef SCU200_TRANSCODE_H
#define SCU200_TRANSCODE_H

#include <linux/ioctl.h>
#include <linux/types.h>

#define SCU200_CODEC_SIGNATURE 0x53435002U
#define SCU200_CODEC_QUEUE_DEPTH 1U
#define SCU200_CODEC_QUEUED_SIGNATURE 0x53435003U
#define SCU200_CODEC_QUEUED_DEPTH 2U
#define SCU200_CODEC_DONE (1U << 1)
#define SCU200_CODEC_ERROR (1U << 2)
#define SCU200_CODEC_KEYFRAME (1U << 0)
#define SCU200_CODEC_NEEDS_INDEPENDENT (1U << 1)

struct scu200_codec_info {
    __u32 signature;
    __u32 capacity;
    __u32 queue_depth;
    __u32 reserved;
};

struct scu200_codec_limits {
    __u32 input_capacity;
    __u32 output_capacity;
};

struct scu200_avc_selftest {
    __u32 status;
    __u32 encoded_bytes;
    __u32 crc32;
};

struct scu200_codec_job {
    __aligned_u64 input;
    __aligned_u64 output;
    __aligned_u64 pts;
    __aligned_u64 result_pts;
    __aligned_u64 cycles;
    __u32 input_bytes;
    __u32 output_capacity;
    __u32 tag;
    __u32 result_tag;
    __u32 output_bytes;
    __u32 flags;
    __u32 status;
    __u32 error_code;
};

#define SCU200_CODEC_INFO _IOR('V', 0x50, struct scu200_codec_info)
#define SCU200_CODEC_RESET _IO('V', 0x51)
#define SCU200_CODEC_JOB _IOWR('V', 0x52, struct scu200_codec_job)
/* Queued endpoint only. ENQUEUE uses input, input_bytes, output_capacity, tag and pts.
 * REAP uses output and output_capacity and returns the oldest completed job.
 * Both operations return EAGAIN when the corresponding queue cannot advance.
 */
#define SCU200_CODEC_ENQUEUE _IOW('V', 0x53, struct scu200_codec_job)
#define SCU200_CODEC_REAP _IOWR('V', 0x54, struct scu200_codec_job)
#define SCU200_CODEC_LIMITS _IOR('V', 0x55, struct scu200_codec_limits)
#define SCU200_CODEC_INPUT_FORMAT _IOR('V', 0x56, __u32)
/* Optional diagnostic. EAGAIN means pending, EOPNOTSUPP means absent. */
#define SCU200_CODEC_AVC_SELFTEST _IOR('V', 0x57, struct scu200_avc_selftest)
#define SCU200_AVC_SELFTEST_PASS 1U
#define SCU200_AVC_SELFTEST_FAIL 2U
#define SCU200_CODEC_INPUT_PRORES 0x66706369U /* FourCC "icpf" */

#endif
