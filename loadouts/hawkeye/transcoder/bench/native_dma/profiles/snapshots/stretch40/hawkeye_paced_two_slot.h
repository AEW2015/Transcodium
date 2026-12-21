/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef HAWKEYE_PACED_TWO_SLOT_H
#define HAWKEYE_PACED_TWO_SLOT_H

#ifdef __KERNEL__
#include <linux/types.h>
typedef u8 hk_u8;
typedef u32 hk_u32;
typedef u64 hk_u64;
#else
#include <stdbool.h>
#include <stdint.h>
typedef uint8_t hk_u8;
typedef uint32_t hk_u32;
typedef uint64_t hk_u64;
#endif

#define HK_GROUP 6U
#define HK_FPS 32U
#define HK_PERIOD_NS (1000000000ULL / HK_FPS)
#define HK_MAX_PICTURES (600U * HK_FPS)
#define HK_STRETCH_FPS 40U
#define HK_STRETCH_PERIOD_NS (1000000000ULL / HK_STRETCH_FPS)
#define HK_STRETCH_PICTURES (600U * HK_STRETCH_FPS)
#define HK_STRETCH_MAGIC "HWPTR040"
#define HK_MAX_INPUT 0x003fff80U
#define HK_MAX_OUTPUT 0x00010000U

struct hk_tag {
	hk_u32 persona_epoch, stream_epoch, sequence;
};

struct hk_fixture {
	const hk_u8 *input, *oracle;
	hk_u32 input_bytes, output_bytes;
	bool keyframe;
};

enum hk_phase {
	HK_EMPTY, HK_UPLOADING, HK_READY, HK_CODEC, HK_FENCED, HK_FETCHING,
};

struct hk_job {
	struct hk_tag tag;
	const struct hk_fixture *fixture;
	enum hk_phase phase;
	hk_u64 release_ns, upload_started_ns, uploaded_ns, submitted_ns, fenced_ns, host_complete_ns;
	hk_u64 phase_ns;
};

struct hk_completion {
	struct hk_tag tag;
	hk_u64 pts, dts;
	hk_u32 length, output_buffer;
	hk_u8 status;
	bool keyframe;
};

struct hk_capture {
	struct hk_tag tag;
	const hk_u8 *bytes;
	hk_u32 length;
	bool ordered_marker, guards_intact;
};

/* A start callback returns 0 when accepted or 1 before taking ownership.
 * A poll returns 0 when ready or 1 to wait. Errors are negative errno.
 * Once a start callback returns 0,
 * it must keep its DMA allocation until its direction's terminal fence.
 * Observing completion does not pop it. Observing a capture does not ACK it.
 * Only release_capture can ACK verified bytes and release their full tag.
 */
struct hk_ops {
	hk_u64 (*now_ns)(void *context);
	int (*upload_start)(void *context, const struct hk_job *job);
	int (*upload_poll)(void *context, const struct hk_job *job);
	int (*submit)(void *context, const struct hk_job *job);
	int (*peek_completion)(void *context, struct hk_completion *completion);
	int (*fetch_start)(void *context, const struct hk_job *job);
	int (*fetch_poll)(void *context, const struct hk_job *job, struct hk_capture *capture);
	int (*release_capture)(void *context, const struct hk_job *job);
	int (*record)(void *context, const struct hk_job *job, const hk_u8 *bytes);
	int (*is_drained)(void *context);
};

struct hk_config {
	struct hk_fixture group[HK_GROUP];
	hk_u32 picture_count, generation, epoch;
	hk_u64 start_ns, phase_timeout_ns;
	bool stretch40;
};

static inline hk_u64 hk_period_ns(const struct hk_config *config)
{
	return config->stretch40 ? HK_STRETCH_PERIOD_NS : HK_PERIOD_NS;
}

static inline hk_u64 hk_release_ns(const struct hk_config *config, hk_u32 sequence)
{
	return config->start_ns + sequence * hk_period_ns(config);
}

struct hk_scheduler {
	const struct hk_config *config;
	struct hk_job slots[2];
	hk_u32 next_upload, next_submit, next_fetch, completed;
	int uploading, fetching;
	int error;
};

enum hk_step { HK_WAIT, HK_PROGRESS, HK_DONE };

int hk_scheduler_init(struct hk_scheduler *state, const struct hk_config *config);
int hk_scheduler_step(struct hk_scheduler *state, const struct hk_ops *ops, void *context);

#endif
