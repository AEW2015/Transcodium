// Exercise the Linux capture CLI with a deterministic clock and transport.
#define _POSIX_C_SOURCE 200809L
#include "codec_pio.h"
#include <assert.h>
#include <time.h>

static uint64_t mock_ns = UINT64_C(7700000000);

static int mock_now(clockid_t clock, struct timespec *time) {
    assert(clock == CLOCK_MONOTONIC || clock == CLOCK_PROCESS_CPUTIME_ID);
    const uint64_t elapsed = clock == CLOCK_MONOTONIC ? mock_ns : mock_ns / 10;
    time->tv_sec = elapsed / UINT64_C(1000000000);
    time->tv_nsec = elapsed % UINT64_C(1000000000);
    return 0;
}

static int mock_sleep(clockid_t clock, int flags, const struct timespec *when,
                      struct timespec *remaining) {
    static unsigned calls;
    static uint64_t interrupted_deadline;
    uint64_t deadline = (uint64_t)when->tv_sec * UINT64_C(1000000000) + when->tv_nsec;
    assert(clock == CLOCK_MONOTONIC && flags == TIMER_ABSTIME && remaining == NULL);
    if (++calls % 2) {
        interrupted_deadline = deadline;
        return EINTR;
    }
    assert(interrupted_deadline == deadline);
    if (mock_ns < deadline) mock_ns = deadline;
    return 0;
}

static int mock_submit(const struct codec_pio_io *io, uint32_t session,
                       uint32_t seq, uint64_t pts, const uint8_t *input,
                       size_t length, uint8_t *output, size_t capacity,
                       uint64_t timeout, struct codec_pio_result *result,
                       struct codec_pio_profile *profile, const struct codec_pio_idle_poll *idle_poll) {
    (void)io; (void)session; (void)timeout;
    assert(pts == seq && length == 1 && capacity >= 1);
    uint64_t start = mock_ns;
    if (idle_poll) {
        assert(idle_poll->interval_ns==UINT64_C(100000));
        assert(idle_poll->wait_until(start+idle_poll->interval_ns)==0);
        assert(mock_ns==start+idle_poll->interval_ns);
    }
    mock_ns = start + (seq == 5 ? UINT64_C(80000000) : UINT64_C(2000000));
    if (profile) *profile = (struct codec_pio_profile){start+10, mock_ns-30, mock_ns-10, 9};
    output[0] = input[0];
    result->output_bytes = 1;
    result->status = 0;
    return 0;
}

#define clock_gettime mock_now
#define clock_nanosleep mock_sleep
#define codec_pio_submit_profiled mock_submit
#include "codec_pio_capture.c"
