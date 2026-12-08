/* SPDX-License-Identifier: GPL-2.0-only */
#include "hawkeye_paced_two_slot.h"
#ifdef __KERNEL__
#include <linux/errno.h>
#include <linux/string.h>
#else
#include <errno.h>
#include <string.h>
#endif

static bool same_tag(const struct hk_tag *a, const struct hk_tag *b)
{
	return a->persona_epoch == b->persona_epoch && a->stream_epoch == b->stream_epoch &&
	       a->sequence == b->sequence;
}

static bool matches_completion(const struct hk_job *job, const struct hk_completion *completion)
{
	return same_tag(&job->tag, &completion->tag) && completion->status == 0 &&
	       completion->pts == job->tag.sequence && completion->dts == job->tag.sequence &&
	       completion->output_buffer == 10 + (job->tag.sequence & 1U) &&
	       completion->keyframe == job->fixture->keyframe && completion->length == job->fixture->output_bytes;
}

int hk_scheduler_init(struct hk_scheduler *state, const struct hk_config *config)
{
	unsigned int index;

	if (!config->picture_count || config->picture_count > HK_MAX_PICTURES ||
	    config->picture_count % HK_GROUP || !config->phase_timeout_ns)
		return -EINVAL;
	for (index = 0; index < HK_GROUP; index++) {
		const struct hk_fixture *frame = &config->group[index];

		if (!frame->input || !frame->input_bytes || frame->input_bytes > HK_CODEC_MAX_INPUT ||
		    !frame->oracle || !frame->output_bytes || frame->output_bytes > HK_MAX_OUTPUT ||
		    !frame->keyframe || frame->input_random_access != (index % 3U == 0))
			return -EINVAL;
	}
	memset(state, 0, sizeof(*state));
	state->config = config;
	state->uploading = -1;
	state->fetching = -1;
	return 0;
}

static int advance(struct hk_scheduler *state, const struct hk_ops *ops, void *context)
{
	const struct hk_config *config = state->config;
	hk_u64 now = ops->now_ns(context);
	struct hk_job *job;
	int index, result, progress = HK_WAIT;

	for (index = 0; index < 2; index++) {
		job = &state->slots[index];
		if (job->phase != HK_EMPTY && (now < job->phase_ns || now - job->phase_ns > config->phase_timeout_ns))
			return -ETIMEDOUT;
	}

	if (state->uploading >= 0) {
		job = &state->slots[state->uploading];
		result = ops->upload_poll(context, job);
		if (result < 0)
			return result;
		if (!result) {
			job->uploaded_ns = job->phase_ns = ops->now_ns(context);
			job->phase = HK_READY;
			state->uploading = -1;
			progress = HK_PROGRESS;
		}
	}

	if (state->fetching >= 0) {
		struct hk_capture capture = { 0 };

		job = &state->slots[state->fetching];
		result = ops->fetch_poll(context, job, &capture);
		if (result < 0)
			return result;
		if (!result) {
			if (!same_tag(&job->tag, &capture.tag) || job->tag.sequence != state->completed ||
			    !capture.ordered_marker || !capture.guards_intact || !capture.bytes ||
			    capture.length != job->fixture->output_bytes ||
			    memcmp(capture.bytes, job->fixture->oracle, capture.length))
				return -EILSEQ;
			result = ops->release_capture(context, job);
			if (result)
				return result < 0 ? result : -EIO;
			job->host_complete_ns = ops->now_ns(context);
			result = ops->record(context, job, capture.bytes);
			if (result)
				return result < 0 ? result : -EIO;
			job->phase = HK_EMPTY;
			state->completed++;
			state->fetching = -1;
			progress = HK_PROGRESS;
		}
	}

	if (state->completed == config->picture_count) {
		result = ops->is_drained(context);
		if (!result)
			return HK_DONE;
		return result < 0 ? result : progress;
	}

	/* A later completion can become visible while the preceding popped
	 * lease is still in C2H. Observe the fence now and pop only after release.
	 */
	job = &state->slots[state->next_fetch & 1U];
	if (state->next_fetch < state->next_submit && job->phase == HK_CODEC) {
		struct hk_completion completion = { 0 };

		result = ops->peek_completion(context, &completion);
		if (result < 0)
			return result;
		if (!result) {
			if (!matches_completion(job, &completion))
				return -EILSEQ;
			job->fenced_ns = job->phase_ns = ops->now_ns(context);
			job->phase = HK_FENCED;
			progress = HK_PROGRESS;
		}
	}

	if (state->uploading < 0 && state->next_upload < config->picture_count) {
		hk_u32 sequence = state->next_upload;
		hk_u64 release = config->start_ns + sequence * HK_PERIOD_NS;
		struct hk_job offered = {
			.tag = {config->generation, config->epoch, sequence},
			.fixture = &config->group[sequence % HK_GROUP],
			.release_ns = release,
		};

		index = sequence & 1U;
		job = &state->slots[index];
		if (job->phase == HK_EMPTY && ops->now_ns(context) >= release) {
			result = ops->upload_start(context, &offered);
			if (result < 0)
				return result;
			if (!result) {
				offered.phase = HK_UPLOADING;
				offered.phase_ns = ops->now_ns(context);
				*job = offered;
				state->uploading = index;
				state->next_upload++;
				progress = HK_PROGRESS;
			}
		}
	}

	job = &state->slots[state->next_submit & 1U];
	if (state->next_submit < state->next_upload && job->phase == HK_READY) {
		result = ops->submit(context, job);
		if (result < 0)
			return result;
		if (!result) {
			job->submitted_ns = job->phase_ns = ops->now_ns(context);
			job->phase = HK_CODEC;
			state->next_submit++;
			progress = HK_PROGRESS;
		}
	}

	index = state->next_fetch & 1U;
	job = &state->slots[index];
	if (state->fetching < 0 && state->next_fetch < state->next_submit && job->phase == HK_FENCED) {
		result = ops->fetch_start(context, job);
		if (result < 0)
			return result;
		if (!result) {
			job->phase_ns = ops->now_ns(context);
			job->phase = HK_FETCHING;
			state->fetching = index;
			state->next_fetch++;
			progress = HK_PROGRESS;
		}
	}
	return progress;
}

int hk_scheduler_step(struct hk_scheduler *state, const struct hk_ops *ops, void *context)
{
	int result;

	if (state->error)
		return state->error;
	result = advance(state, ops, context);
	if (result < 0)
		state->error = result;
	return result;
}

/* SPDX-License-Identifier: GPL-2.0-only */
static void hk_descriptor_bits(hk_u32 words[HK_DESCRIPTOR_WORDS],
			       unsigned int lsb, unsigned int width, hk_u64 value)
{
	unsigned int bit;

	for (bit = 0; bit < width; bit++)
		if (value & (1ULL << bit))
			words[(lsb + bit) / 32] |= 1U << ((lsb + bit) % 32);
}

void hk_build_descriptor(const struct hk_job *job, hk_u32 words[HK_DESCRIPTOR_WORDS])
{
	const hk_u32 slot = job->tag.sequence & 1U;

	memset(words, 0, HK_DESCRIPTOR_WORDS * sizeof(*words));
	hk_descriptor_bits(words, 1, 1, job->fixture->input_random_access);
	hk_descriptor_bits(words, 2, 64, job->tag.sequence);
	hk_descriptor_bits(words, 66, 64, job->tag.sequence);
	hk_descriptor_bits(words, 130, 32, HK_MAX_OUTPUT);
	hk_descriptor_bits(words, 162, 32, job->fixture->input_bytes);
	hk_descriptor_bits(words, 194, 64, HK_OUTPUT_BASE + slot * HK_OUTPUT_STRIDE);
	hk_descriptor_bits(words, 258, 64, slot * HK_INPUT_STRIDE);
	hk_descriptor_bits(words, 322, 32, 10 + slot);
	hk_descriptor_bits(words, 354, 32, slot);
	hk_descriptor_bits(words, 386, 32, job->tag.sequence);
	hk_descriptor_bits(words, 418, 32, job->tag.stream_epoch);
	hk_descriptor_bits(words, 450, 32, job->tag.persona_epoch);
}
