#!/usr/bin/env python3
"""Score one HawkEye paced replay from measured host timestamps."""

import argparse
from bisect import bisect_right
import hashlib
import json
import math
from pathlib import Path

NS_PER_SECOND = 1_000_000_000
REPLAY_SIZES = {15: [3840, 2160], 24: [2560, 1440], 32: [1920, 1080], 40: [1920, 1080]}


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def percentile(values, fraction):
    return sorted(values)[math.ceil(fraction * len(values)) - 1]


def score(trace, manifest, fps, seconds, playout_ns, queue_capacity, group_pictures=None, *, release_count=None):
    output_size = manifest.get("output_size", [1920, 1080])
    require(fps in REPLAY_SIZES and output_size == REPLAY_SIZES[fps] and
            seconds > 0 and playout_ns > 0 and queue_capacity > 0,
            "invalid HawkEye schedule, playout or queue size")
    header, *frames = trace
    fixture = manifest["frames"]
    group_pictures = len(fixture) if group_pictures is None else group_pictures
    require(6 <= group_pictures <= len(fixture), "qualification needs at least six approved pictures per group")
    expected = fixture[:group_pictures]
    distinct_inputs = len({frame["input_sha256"] for frame in expected})
    distinct_outputs = len({frame["output_sha256"] for frame in expected})
    require(min(distinct_inputs, distinct_outputs) >= 6,
            "qualification needs at least six distinct input and output access units")
    expected_count = fps * seconds if release_count is None else release_count
    if release_count is not None:
        require(expected_count == group_pictures and expected_count <= fps * seconds,
                "a finite replay must offer its approved fixture exactly once")
    require(len(frames) == expected_count, f"expected {expected_count} completed frames, got {len(frames)}")
    require(expected[0].get("random_access", True) and expected[0]["keyframe"] and
            expected_count % group_pictures == 0,
            "qualification fixture must repeat complete approved picture groups")
    if group_pictures < len(fixture):
        require(fixture[group_pictures].get("random_access") and fixture[group_pictures]["keyframe"],
                "qualification prefix must end before a random-access picture in both streams")
    require(header["scheduled_fps"] == fps and header["output_size"] == output_size and
            header["persona_id"] == manifest.get("persona_id", 1), "trace profile differs from the fixture")
    require(header["release_clock"] == "CLOCK_MONOTONIC", "host boundaries must share CLOCK_MONOTONIC")
    start = header["start_ns"]
    latencies, codec_times, upload_times, fetch_times = [], [], [], []
    completed = []
    high_water = 0
    retired_at_release = 0
    late = period_late = 0
    input_bytes = output_bytes = 0
    backlog_by_minute = {}
    for index, frame in enumerate(frames):
        fixture = expected[index % len(expected)]
        require(frame["sequence"] == index and frame["fixture_index"] == index % len(expected),
                f"lost, reordered or repeated sequence at picture {index}")
        require(frame["input_sha256"] == fixture["input_sha256"] and
                frame["output_sha256"] == fixture["output_sha256"] and
                frame["input_bytes"] == fixture["input_bytes"] and frame["output_bytes"] == fixture["output_bytes"],
                f"fixture or encoded output mismatch at picture {index}")
        release = start + index * NS_PER_SECOND // fps
        require(frame["scheduled_release_ns"] == release and frame["pts"] == frame["dts"] == index,
                f"schedule or 1/{fps} timestamps differ at picture {index}")
        uploaded, submitted, fenced, done = (frame[key] for key in (
            "uploaded_ns", "submitted_ns", "fenced_ns", "host_complete_ns"))
        require(release <= uploaded <= submitted <= fenced <= done and (not completed or done > completed[-1]),
                f"invalid stage ordering at picture {index}")
        while retired_at_release < len(completed) and completed[retired_at_release] <= release:
            retired_at_release += 1
        current_backlog = index + 1 - retired_at_release
        high_water = max(high_water, current_backlog)
        minute = index // (fps * 60)
        backlog_by_minute[minute] = max(backlog_by_minute.get(minute, 0), current_backlog)
        latency = done - release
        late += latency > playout_ns
        period_late += latency * fps > NS_PER_SECOND
        latencies.append(latency)
        upload_times.append(uploaded - release)
        codec_times.append(fenced - submitted)
        fetch_times.append(done - fenced)
        completed.append(done)
        input_bytes += frame["input_bytes"]
        output_bytes += frame["output_bytes"]

    completion_span = completed[-1] - completed[0]
    cadence = (expected_count - 1) * NS_PER_SECOND / completion_span
    require(header["drained_ns"] >= completed[-1] and header["outstanding_at_drain"] == 0,
            "host drain did not verify empty queues")

    def backlog_after(released):
        boundary = start + released * NS_PER_SECOND // fps
        return released - bisect_right(completed, boundary, hi=released)

    backlog_at_minute_end = [backlog_after(released) for released in range(60 * fps, expected_count + 1, 60 * fps)]
    # Align both observations to the same fixture phase. Use the first minute
    # for sustained runs and the first complete group for shorter traces.
    baseline_releases = (60 * fps // group_pictures) * group_pictures if seconds >= 120 else group_pictures
    baseline_releases = max(group_pictures, baseline_releases)
    baseline_backlog = backlog_after(baseline_releases)
    end_backlog = backlog_after(expected_count)
    no_growth = baseline_releases < expected_count and end_backlog <= baseline_backlog

    # A finite window of N completions contains N-1 intervals. At the offered
    # cadence the measured span may include at most one extra release interval.
    cadence_pass = ((expected_count - 1) * NS_PER_SECOND > 30 * completion_span if fps == 32 else
                    completion_span <= seconds * NS_PER_SECOND)
    duration_pass = release_count is None and (seconds == 600 if fps in (32, 40) else True)
    passed = (duration_pass and cadence_pass and no_growth and late == 0 and high_water <= queue_capacity and
              header["transport"] == "pcie-dma" and header["routed_timing_pass"] is True)
    return {"qualified": passed, "completed_pictures": expected_count, "scheduled_fps": fps,
            "output_size": output_size, "cadence_pass": cadence_pass, "qualification_duration_pass": duration_pass,
            "fixture_group_pictures": group_pictures, "distinct_input_access_units": distinct_inputs,
            "distinct_output_access_units": distinct_outputs,
            "measured_first_to_last_fps": cadence, "deadline_misses": late, "playout_budget_ns": playout_ns,
            "latency_exceeds_release_period": period_late,
            "queue_capacity": queue_capacity, "peak_scheduled_backlog": high_water,
            "peak_backlog_by_minute": list(backlog_by_minute.values()),
            "backlog_at_minute_end": backlog_at_minute_end,
            "baseline_backlog_after_releases": baseline_releases, "baseline_scheduled_backlog": baseline_backlog,
            "scheduled_backlog_at_end": end_backlog, "no_backlog_growth": no_growth,
            "latency_ns": {"median": percentile(latencies, .5), "p99": percentile(latencies, .99),
                           "maximum": max(latencies)},
            "stage_p99_ns": {"release_to_uploaded": percentile(upload_times, .99),
                             "submit_to_fence": percentile(codec_times, .99),
                             "fence_to_host": percentile(fetch_times, .99)},
            "startup_ns": completed[0] - start,
            "drain_after_last_release_ns": header["drained_ns"] - frames[-1]["scheduled_release_ns"],
            "h2c_payload_bytes": input_bytes, "c2h_payload_bytes": output_bytes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path, help="JSONL header followed by one completed picture per line")
    parser.add_argument("manifest", type=Path, help="pinned fixture and encoded output hashes")
    parser.add_argument("--fps", type=int, choices=tuple(REPLAY_SIZES), default=32)
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--playout-ms", type=int, required=True)
    parser.add_argument("--queue-capacity", type=int, required=True)
    parser.add_argument("--group-pictures", type=int, help="repeat this verified random-access prefix of the fixture")
    args = parser.parse_args()
    trace = [json.loads(line) for line in args.trace.read_text().splitlines() if line.strip()]
    report = score(trace, json.loads(args.manifest.read_text()), args.fps, args.seconds,
                   args.playout_ms * 1_000_000, args.queue_capacity, args.group_pictures)
    report.update(trace_sha256=digest(args.trace), fixture_manifest_sha256=digest(args.manifest))
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["qualified"] else 1)


if __name__ == "__main__":
    main()
