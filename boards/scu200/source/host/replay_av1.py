"""Validate AV1 output byte for byte on the native SCU200 queue."""

import argparse
from contextlib import ExitStack
import hashlib
import json
from math import ceil
import os
from pathlib import Path
from statistics import median
import time

from capture import Codec, queued_results


def load_fixtures(fixtures, frames):
    sources, parts = {}, []
    offset = 0
    for fixture in dict.fromkeys(fixtures):
        manifest = json.loads((fixture / "replay.json").read_text())
        if not manifest or (frames is not None and not 1 <= frames <= len(manifest)):
            raise ValueError("Replay frame count is outside the fixture")
        pictures = []
        for index, record in enumerate(manifest[:frames]):
            payload = (fixture / f"input-{index}.bin").read_bytes()
            expected = (fixture / f"expected-{index}.obu").read_bytes()
            if len(payload) != record["input_bytes"] or len(expected) != record["av1_bytes"]:
                raise ValueError("Prepared replay files do not match the manifest")
            pictures.append(dict(offset=offset, size=len(payload), expected=expected,
                                 keyframe=record["keyframe"]))
            parts.append(payload)
            offset += len(payload)
        sources[fixture] = pictures
    playlists = [sources[fixture] for fixture in fixtures]
    if len({len(playlist) for playlist in playlists}) != 1:
        raise ValueError("Concurrent replay streams need equal picture counts")
    units = [picture for pictures in zip(*playlists) for picture in pictures]
    return units, b"".join(parts)


def load_fixed_prores(fixture, packets, frames=3):
    if not 0 < frames <= 2**32:
        raise ValueError("The ProRes frame count does not fit the hardware tag")
    units, parts = [], []
    offset = 0
    for index in range(frames):
        payload = (packets / f"packet-{index}.icpf").read_bytes()
        expected = (fixture / f"rtl-{index}.obu").read_bytes()
        if (len(payload) < 8 or not expected or payload[4:8] != b"icpf" or
                int.from_bytes(payload[:4], "big") != len(payload)):
            raise ValueError(f"Invalid ProRes packet or AV1 reference for frame {index}")
        units.append(dict(offset=offset, size=len(payload), expected=expected, keyframe=index == 0))
        parts.append(payload)
        offset += len(payload)
    return units, b"".join(parts)


def cadence(rows):
    latency = sorted(row["release_to_reap_ms"] for row in rows)
    measurements = dict(frames=len(rows), bytes=sum(row["av1_bytes"] for row in rows),
                        median_ms=median(latency), p95_ms=latency[ceil(len(latency) * 0.95) - 1],
                        p99_ms=latency[ceil(len(latency) * 0.99) - 1],
                        peak_ms=latency[-1],
                        deadline_misses_100ms=sum(age > 100 for age in latency))
    if len(rows) > 1:
        first, last = rows[min(12, len(rows) - 2)], rows[-1]
        measurements["steady_fps"] = ((last["frame"] - first["frame"]) * 1e9 /
                                      (last["completed_ns"] - first["completed_ns"]))
        measurements["backlog_growth_ms"] = last["release_to_reap_ms"] - first["release_to_reap_ms"]
    return measurements


def run(device, fixture, output, frames, pace_fps, additional_fixtures=(), loops=1,
        synchronized=False, prores_packets=None, queue_depth=None, verify_only=False,
        progress_interval=0):
    fixtures = [fixture, *additional_fixtures]
    streams = len(fixtures)
    if (streams > 1 or synchronized) and pace_fps is None:
        raise ValueError("Concurrent replay requires a per-stream frame rate")
    if prores_packets is None:
        units, data = load_fixtures(fixtures, frames)
        input_fourcc = b"avr1"
    else:
        if streams != 1 or synchronized:
            raise ValueError("ProRes replay accepts one input stream")
        units, data = load_fixed_prores(fixture, prores_packets, 3 if frames is None else frames)
        input_fourcc = b"p4a1"
    jobs = len(units) * loops
    if not 0 < jobs <= 2**32:
        raise ValueError("Replay job count does not fit the hardware tag")
    if loops > 1 and any(not unit["keyframe"] for unit in units[:streams]):
        raise ValueError("Each repeated playlist must open with a keyframe")
    queue_rate = pace_fps if synchronized or pace_fps is None else pace_fps * streams
    jobs_per_release = streams if synchronized else 1
    jobs_per_epoch = len(units) if prores_packets is not None else jobs
    epochs = loops if prores_packets is not None else 1
    output.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(device, os.O_RDWR | os.O_CLOEXEC)
    try:
        codec = Codec(descriptor)
        if codec.signature != 0x53435003 or codec.input_format != int.from_bytes(input_fourcc, "little"):
            raise ValueError(f"Load the SCU200 image advertising {input_fourcc.decode()} before testing")
        if queue_depth is not None:
            if not 1 <= queue_depth <= codec.queue_depth:
                raise ValueError(f"Queue depth must be between 1 and {codec.queue_depth}")
            codec.queue_depth = queue_depth
        elif pace_fps is None:
            codec.queue_depth = 1
        codec.reset()
        results = []
        with ExitStack() as files:
            captures = None if verify_only else [
                files.enter_context((output / ("capture.obu" if streams == 1 else
                                               f"stream-{stream}.obu")).open("wb"))
                for stream in range(streams)
            ]
            start = time.monotonic_ns()
            cpu_start = time.process_time_ns()
            progress_interval_ns = progress_interval * 1_000_000_000
            next_progress = start + progress_interval_ns
            missed_deadlines = 0
            verification_cpu_ns = 0
            for epoch in range(epochs):
                if epoch:
                    codec.reset()
                first_pts = epoch * jobs_per_epoch
                epoch_start = (start + first_pts * 1_000_000_000 // queue_rate
                               if queue_rate else time.monotonic_ns())
                for tag, _, released, size, submitted, _, _, complete, job, av1 in queued_results(
                    codec, units, data, jobs_per_epoch, first_pts, epoch_start, queue_rate, jobs_per_release
                ):
                    verification_start = time.process_time_ns()
                    pts = first_pts + tag
                    frame, stream = divmod(pts, streams)
                    record = units[tag % len(units)]
                    expected = record["expected"]
                    if ((job.status & 7) != 2 or job.error_code or job.output_bytes != len(av1) or
                            job.result_tag != tag or job.result_pts != pts or
                            bool(job.flags & 1) != record["keyframe"] or av1 != expected):
                        raise RuntimeError(
                            f"Frame {pts} failed verification. Status {job.status}, error {job.error_code}, "
                            f"received {len(av1)} bytes, expected {len(expected)}."
                        )
                    if captures is not None:
                        captures[stream].write(av1)
                        if streams == 1:
                            (output / f"frame-{frame}.obu").write_bytes(av1)
                    result = dict(frame=frame, stream=stream, input_bytes=size, av1_bytes=len(av1),
                                  sha256=hashlib.sha256(av1).hexdigest(), pcie_cycles=job.cycles,
                                  submit_to_reap_ms=(complete - submitted) / 1e6, tag=tag,
                                  completed_ns=complete - start)
                    if pace_fps:
                        result["release_to_submit_ms"] = (submitted - released) / 1e6
                        result["release_to_reap_ms"] = (complete - released) / 1e6
                        missed_deadlines += result["release_to_reap_ms"] > 100
                    results.append(result)
                    if streams == 1 and not verify_only:
                        print(json.dumps(result), flush=True)
                    if progress_interval_ns and complete >= next_progress:
                        print(f"SCU200_AV1_REPLAY_PROGRESS frames={len(results)}/{jobs} "
                              f"elapsed_s={(complete - start) / 1e9:.1f} "
                              f"deadline_misses_100ms={missed_deadlines}", flush=True)
                        next_progress = complete + progress_interval_ns
                    verification_cpu_ns += time.process_time_ns() - verification_start
            cpu_ns = time.process_time_ns() - cpu_start
            elapsed_ns = time.monotonic_ns() - start
        (output / "verification.json").write_text(json.dumps(results, indent=2) + "\n")
        if pace_fps:
            measurements = [dict(stream=stream, fixture=str(fixtures[stream]),
                                 **cadence(results[stream::streams])) for stream in range(streams)]
            summary = dict(streams=measurements, queue_depth=codec.queue_depth, offered_fps=pace_fps,
                           synchronized_releases=synchronized, fixture_loops=loops,
                           host_cpu_percent=cpu_ns * 100 / elapsed_ns,
                           host_cpu_percent_excluding_verification=(cpu_ns - verification_cpu_ns) * 100 / elapsed_ns,
                           max_release_to_reap_ms=max(row["peak_ms"] for row in measurements),
                           deadline_misses_100ms=sum(row["deadline_misses_100ms"] for row in measurements))
            (output / "cadence.json").write_text(json.dumps(summary, indent=2) + "\n")
        result_label = "AV1_NATIVE_REPLAY_PASS" if prores_packets is None else "PRORES_AV1_NATIVE_PASS"
        print(f"{result_label} frames={len(results)} bytes={sum(r['av1_bytes'] for r in results)}")
    finally:
        os.close(descriptor)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("device", type=Path)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--frames", type=int, help="verify the first N pictures in the fixture")
    parser.add_argument("--prores-packets", type=Path,
                        help="submit original ProRes packets and verify against the fixed-picture XSim output")
    parser.add_argument("--pace-fps", type=int, choices=(30, 32, 40, 60, 120),
                        help="offer pictures at the selected per-stream frame rate")
    parser.add_argument("--queue-depth", type=int,
                        help="limit jobs in flight, including during an unpaced run")
    parser.add_argument("--stream-fixture", type=Path, action="append", default=[],
                        help="append one paced stream from this fixture, repeat as needed")
    parser.add_argument("--loops", type=int, default=1,
                        help="repeat the playlist, resetting ProRes reference state at each new keyframe")
    parser.add_argument("--verify-only", action="store_true",
                        help="check every result and save timing without saving video captures")
    parser.add_argument("--progress-interval", type=int, default=0, metavar="SECONDS",
                        help="print replay progress at this interval, or 0 to disable")
    parser.add_argument("--sync-releases", action="store_true",
                        help="offer equal-timestamp pictures from every stream together")
    args = parser.parse_args()
    if args.progress_interval < 0:
        parser.error("--progress-interval must be nonnegative")
    run(args.device, args.fixture, args.output, args.frames, args.pace_fps,
        args.stream_fixture, args.loops, args.sync_releases, args.prores_packets, args.queue_depth,
        args.verify_only, args.progress_interval)


if __name__ == "__main__":
    main()
