/* SPDX-License-Identifier: GPL-2.0-only */
#include "hawkeye_paced_two_slot.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define STEP_NS 50000ULL
#define MS 1000000ULL
#define CHECK(expr) do { if (!(expr)) { \
	fprintf(stderr, "%s:%d failed: %s\n", __FILE__, __LINE__, #expr); exit(1); \
} } while (0)

enum fault {
	NO_FAULT, STALE_COMPLETION, WRONG_SEQUENCE, BAD_STATUS,
	STALE_CAPTURE, BAD_MARKER, BAD_GUARD, BAD_BYTES, HUNG_H2C, HUNG_C2H,
};

enum mock_slot { FREE, UPLOADING, READY, SUBMITTED, FETCHING };

struct mock {
	hk_u64 now, upload_due, capture_due, codec_idle_at;
	hk_u64 completion_due[2];
	enum mock_slot slots[2];
	unsigned int submit, peek, pop, release, records;
	unsigned int upload_during_codec, upload_during_capture, fence_during_capture;
	unsigned int active_upload, active_fetch;
	enum fault fault;
	const struct hk_config *config;
	hk_u8 payload[HK_MAX_OUTPUT];
	FILE *receipt;
};

static unsigned int slot(const struct hk_job *job)
{
	return job->tag.sequence & 1U;
}

static void check_job(const struct mock *mock, const struct hk_job *job)
{
	CHECK(job->tag.persona_epoch == mock->config->generation);
	CHECK(job->tag.stream_epoch == mock->config->epoch);
	CHECK(job->fixture == &mock->config->group[job->tag.sequence % HK_GROUP]);
	CHECK(job->release_ns == mock->config->start_ns + job->tag.sequence * (mock->config->stretch40 ? 25000000ULL : 31250000ULL));
}

static hk_u64 now_ns(void *context)
{
	return ((struct mock *)context)->now;
}

static int upload_start(void *context, const struct hk_job *job)
{
	struct mock *mock = context;
	unsigned int index = slot(job);

	check_job(mock, job);
	CHECK(job->upload_started_ns == mock->now && mock->now >= job->release_ns);
	CHECK(mock->slots[index] == FREE);
	CHECK(!mock->active_upload);
	if (mock->codec_idle_at > mock->now) {
		CHECK(mock->slots[index ^ 1U] == SUBMITTED);
		mock->upload_during_codec++;
	}
	if (mock->active_fetch) {
		CHECK(mock->slots[index ^ 1U] == FETCHING);
		mock->upload_during_capture++;
	}
	mock->active_upload = job->tag.sequence + 1;
	mock->upload_due = mock->now + 9 * MS;
	mock->slots[index] = UPLOADING;
	return 0;
}

static int upload_poll(void *context, const struct hk_job *job)
{
	struct mock *mock = context;

	check_job(mock, job);
	CHECK(mock->active_upload == job->tag.sequence + 1 && mock->slots[slot(job)] == UPLOADING);
	if (mock->fault == HUNG_H2C || mock->now < mock->upload_due)
		return 1;
	mock->active_upload = 0;
	mock->slots[slot(job)] = READY;
	return 0;
}

static int submit(void *context, const struct hk_job *job)
{
	struct mock *mock = context;
	unsigned int index = slot(job);
	hk_u64 begin;

	check_job(mock, job);
	CHECK(job->tag.sequence == mock->submit && mock->slots[index] == READY);
	CHECK(job->uploaded_ns <= mock->now);
	begin = mock->codec_idle_at > mock->now ? mock->codec_idle_at : mock->now;
	/* One accelerated result exposes the next fence while C2H still owns its peer. */
	if (job->tag.sequence == 2 || (mock->config->stretch40 && job->tag.sequence == 4))
		mock->codec_idle_at = begin + 6 * MS;
	else
		mock->codec_idle_at = begin + (index ? 26 : 22) * MS;
	mock->completion_due[index] = mock->codec_idle_at;
	mock->slots[index] = SUBMITTED;
	mock->submit++;
	return 0;
}

static int peek_completion(void *context, struct hk_completion *completion)
{
	struct mock *mock = context;
	unsigned int sequence = mock->pop, index = sequence & 1U;
	const struct hk_fixture *fixture = &mock->config->group[sequence % HK_GROUP];

	CHECK(sequence < mock->submit && mock->slots[index] == SUBMITTED);
	if (mock->now < mock->completion_due[index])
		return 1;
	CHECK(mock->peek == sequence);
	mock->peek++;
	if (mock->active_fetch)
		mock->fence_during_capture++;
	*completion = (struct hk_completion) {
		.tag = {mock->config->generation, mock->config->epoch, sequence},
		.pts = sequence,
		.dts = sequence,
		.length = fixture->output_bytes,
		.output_buffer = 10 + index,
		.keyframe = fixture->keyframe,
	};
	if (mock->fault == STALE_COMPLETION)
		completion->tag.persona_epoch--;
	if (mock->fault == WRONG_SEQUENCE)
		completion->tag.sequence += 2;
	if (mock->fault == BAD_STATUS)
		completion->status = 1;
	return 0;
}

static int fetch_start(void *context, const struct hk_job *job)
{
	struct mock *mock = context;

	check_job(mock, job);
	CHECK(!mock->active_fetch && job->tag.sequence == mock->pop);
	CHECK(mock->peek > mock->pop && mock->slots[slot(job)] == SUBMITTED);
	CHECK(job->fenced_ns >= mock->completion_due[slot(job)]);
	mock->slots[slot(job)] = FETCHING;
	mock->active_fetch = job->tag.sequence + 1;
	if (job->tag.sequence == 1 || (mock->config->stretch40 && job->tag.sequence == 4))
		mock->capture_due = mock->now + 15 * MS;
	else
		mock->capture_due = mock->now + 5 * MS;
	mock->pop++;
	return 0;
}

static int fetch_poll(void *context, const struct hk_job *job, struct hk_capture *capture)
{
	struct mock *mock = context;

	check_job(mock, job);
	CHECK(mock->active_fetch == job->tag.sequence + 1 && mock->slots[slot(job)] == FETCHING);
	if (mock->fault == HUNG_C2H || mock->now < mock->capture_due)
		return 1;
	memcpy(mock->payload, job->fixture->oracle, job->fixture->output_bytes);
	*capture = (struct hk_capture) {
		.tag = job->tag,
		.bytes = mock->payload,
		.length = job->fixture->output_bytes,
		.ordered_marker = mock->fault != BAD_MARKER,
		.guards_intact = mock->fault != BAD_GUARD,
	};
	if (mock->fault == STALE_CAPTURE)
		capture->tag.stream_epoch--;
	if (mock->fault == BAD_BYTES)
		mock->payload[0] ^= 1;
	return 0;
}

static int release_capture(void *context, const struct hk_job *job)
{
	struct mock *mock = context;

	check_job(mock, job);
	CHECK(mock->fault == NO_FAULT && job->tag.sequence == mock->release);
	CHECK(mock->active_fetch == job->tag.sequence + 1 && mock->slots[slot(job)] == FETCHING);
	CHECK(mock->now >= mock->capture_due);
	mock->slots[slot(job)] = FREE;
	mock->active_fetch = 0;
	mock->release++;
	return 0;
}

static void write_uint(FILE *output, hk_u64 value, unsigned int bytes)
{
	unsigned int index;

	for (index = 0; index < bytes; index++)
		CHECK(fputc((value >> (8 * index)) & 255, output) != EOF);
}

static int record(void *context, const struct hk_job *job, const hk_u8 *bytes)
{
	struct mock *mock = context;
	FILE *output = mock->receipt;

	CHECK(output && mock->records == job->tag.sequence && mock->release == mock->records + 1);
	CHECK(job->host_complete_ns == mock->now && bytes == mock->payload);
	write_uint(output, job->tag.sequence, 4);
	write_uint(output, job->fixture->output_bytes, 4);
	write_uint(output, job->uploaded_ns, 8);
	write_uint(output, job->submitted_ns, 8);
	write_uint(output, job->fenced_ns, 8);
	write_uint(output, job->host_complete_ns, 8);
	if (mock->config->stretch40)
		write_uint(output, job->upload_started_ns, 8);
	CHECK(fwrite(bytes, 1, job->fixture->output_bytes, output) == job->fixture->output_bytes);
	mock->records++;
	return 0;
}

static int is_drained(void *context)
{
	struct mock *mock = context;

	CHECK(mock->records == mock->config->picture_count);
	CHECK(!mock->active_upload && !mock->active_fetch);
	CHECK(mock->submit == mock->pop && mock->pop == mock->release);
	CHECK(mock->slots[0] == FREE && mock->slots[1] == FREE);
	return 0;
}

static const struct hk_ops ops = {
	.now_ns = now_ns, .upload_start = upload_start, .upload_poll = upload_poll, .submit = submit,
	.peek_completion = peek_completion, .fetch_start = fetch_start, .fetch_poll = fetch_poll,
	.release_capture = release_capture, .record = record, .is_drained = is_drained,
};

static hk_u32 read_uint(const hk_u8 *p)
{
	return p[0] | ((hk_u32)p[1] << 8) | ((hk_u32)p[2] << 16) | ((hk_u32)p[3] << 24);
}

static hk_u8 *load_fixtures(const char *name, struct hk_config *config)
{
	FILE *file = fopen(name, "rb");
	const hk_u8 *cursor;
	hk_u8 *data;
	long length;
	unsigned int index;

	CHECK(file && !fseek(file, 0, SEEK_END));
	length = ftell(file);
	CHECK(length > 56 && length <= 64 * 1024 * 1024 && !fseek(file, 0, SEEK_SET));
	data = malloc((size_t)length);
	CHECK(data && fread(data, 1, length, file) == (size_t)length && !fclose(file));
	CHECK(!memcmp(data, "HWPFX001", 8));
	cursor = data + 56;
	for (index = 0; index < HK_GROUP; index++) {
		struct hk_fixture *fixture = &config->group[index];

		fixture->input_bytes = read_uint(data + 8 + 4 * index);
		fixture->output_bytes = read_uint(data + 32 + 4 * index);
		CHECK((unsigned long)(data + length - cursor) >=
		      (hk_u64)fixture->input_bytes + fixture->output_bytes);
		fixture->input = cursor;
		cursor += fixture->input_bytes;
		fixture->oracle = cursor;
		cursor += fixture->output_bytes;
		fixture->keyframe = index % 3 == 0;
	}
	CHECK(cursor == data + length);
	return data;
}

static void exercise(const struct hk_config *config, const char *receipt, enum fault fault)
{
	struct hk_scheduler state;
	struct mock mock = {.now = config->start_ns, .fault = fault, .config = config};
	hk_u64 elapsed_limit = config->picture_count * hk_period_ns(config) + config->phase_timeout_ns;
	int result = HK_WAIT;

	if (receipt) {
		mock.receipt = fopen(receipt, "wb");
		const char *magic = config->stretch40 ? HK_STRETCH_MAGIC : "HWPTR001";

		CHECK(mock.receipt && fwrite(magic, 1, 8, mock.receipt) == 8);
		write_uint(mock.receipt, config->picture_count, 4);
		write_uint(mock.receipt, HK_GROUP, 4);
		write_uint(mock.receipt, config->start_ns, 8);
		write_uint(mock.receipt, 0, 8);
	}
	CHECK(!hk_scheduler_init(&state, config));
	while (result >= 0 && result != HK_DONE && mock.now - config->start_ns < elapsed_limit) {
		result = hk_scheduler_step(&state, &ops, &mock);
		if (result == HK_WAIT)
			mock.now += STEP_NS;
	}
	if (fault) {
		int expected = fault == HUNG_H2C || fault == HUNG_C2H ? -ETIMEDOUT : -EILSEQ;

		CHECK(result == expected && !mock.release && !mock.records);
		if (fault == STALE_COMPLETION || fault == WRONG_SEQUENCE || fault == BAD_STATUS)
			CHECK(!mock.pop);
		if (fault == HUNG_H2C)
			CHECK(mock.active_upload && !mock.pop);
		else if (fault != STALE_COMPLETION && fault != WRONG_SEQUENCE && fault != BAD_STATUS)
			CHECK(mock.active_fetch);
		CHECK(hk_scheduler_step(&state, &ops, &mock) == expected);
		return;
	}
	CHECK(result == HK_DONE && state.completed == config->picture_count);
	CHECK(mock.upload_during_codec && mock.upload_during_capture && mock.fence_during_capture);
	CHECK(!fseek(mock.receipt, 24, SEEK_SET));
	write_uint(mock.receipt, mock.now, 8);
	CHECK(!fclose(mock.receipt));
	printf("pictures=%u upload_during_codec=%u upload_during_opposite_capture=%u fence_during_opposite_capture=%u\n",
	       state.completed, mock.upload_during_codec, mock.upload_during_capture, mock.fence_during_capture);
}

int main(int argc, char **argv)
{
	struct hk_config config = {.generation = 51, .epoch = 23, .start_ns = 1000 * MS,
		.phase_timeout_ns = 100 * MS};
	hk_u8 *data;
	unsigned int fault;

	CHECK(argc == 3 || (argc == 4 && strcmp(argv[3], "--stretch40") == 0));
	config.stretch40 = argc == 4;
	data = load_fixtures(argv[1], &config);
	if (config.stretch40) {
		struct hk_scheduler state;

		config.start_ns += 123;
		config.picture_count = HK_MAX_PICTURES;
		CHECK(hk_scheduler_init(&state, &config) == -EINVAL);
		config.picture_count = HK_STRETCH_PICTURES;
	} else {
		config.picture_count = HK_MAX_PICTURES;
	}
	exercise(&config, argv[2], NO_FAULT);
	if (!config.stretch40)
		config.picture_count = HK_GROUP;
	for (fault = STALE_COMPLETION; fault <= HUNG_C2H; fault++)
		exercise(&config, NULL, fault);
	printf("fault_cases=%u all blocked unsafe ACK/release\n", fault - 1);
	free(data);
	return 0;
}
