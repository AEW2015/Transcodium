#!/usr/bin/env python3
"""Compare shared and replicated engines using verified ProRes/AV1 RTL traces."""

import argparse
from dataclasses import dataclass, field
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path


PS_PER_MS = 1_000_000_000
PS_PER_SECOND = 1_000 * PS_PER_MS
STAGES = ("upload", "decode_scale", "av1", "output_fence")
ARCHITECTURES = {
    "shared": set(),
    "private_decode": {"decode_scale"},
    "private_decode_and_encoder": {"decode_scale", "av1"},
}


def digest(data):
    return sha256(data).hexdigest()


def to_ms(value):
    return value / PS_PER_MS


@dataclass(frozen=True)
class Picture:
    durations_ps: tuple[int, int, int, int]
    compressed_bytes: int
    av1_bytes: int
    av1_sha256: str


@dataclass
class Job:
    stream: int
    sequence: int
    source_frame: int
    arrival_ps: int
    deadline_ps: int | None
    picture: Picture
    stage: dict = field(default_factory=dict)

    @property
    def completion_ps(self):
        return self.stage["output_fence"]["fenced_ps"]


def load_trace(path):
    data = path.read_bytes()
    trace = json.loads(data)
    capture = path.with_name("capture.obu").read_bytes()
    if len(capture) != trace["capture"]["bytes"] or digest(capture) != trace["capture"]["sha256"]:
        raise ValueError(f"Unexpected encoded capture for {path}")
    pictures = []
    offset = 0
    while (event := trace["events"].get(f"camera_{len(pictures)}")) is not None:
        if event["frame"] != len(pictures) or event["native_fences"] != 1:
            raise ValueError(f"Nonconsecutive or unfenced picture in {path}")
        durations = (
            event["load_fence_ps"] - event["load_submit_ps"],
            event["reader_begin_ps"] - event["decode_begin_ps"],
            event["complete_ps"] - event["reader_begin_ps"],
            event["output_retire_ps"] - event["complete_ps"],
        )
        end = offset + event["d2h_bytes"]
        if not all(value > 0 for value in durations) or end <= offset or end > len(capture):
            raise ValueError(f"Invalid service times or output length in {path}")
        pictures.append(Picture(durations, event["load_bytes"], end - offset, digest(capture[offset:end])))
        offset = end
    if not pictures or offset != len(capture):
        raise ValueError(f"Encoded capture length disagrees with frame events in {path}")
    return pictures, {
        "name": trace["fixture"], "result": str(path), "result_sha256": digest(data),
        "scope": trace["scope"], "capture_sha256": digest(capture),
        "clocks_mhz": trace["clocks_mhz"], "ddr_delays_ns": trace["ddr_delays_ns"],
        "unique_source_pictures": len(pictures),
    }


def make_jobs(clips, fps, repeats, stagger, playout_ps):
    jobs = []
    period = Fraction(PS_PER_SECOND, fps) if fps else 0
    for stream, clip in enumerate(clips):
        offset = period / 2 if stagger and stream == 1 else 0
        for sequence, picture in enumerate(clip * repeats):
            arrival_ps = int(offset + period * sequence)
            jobs.append(Job(stream, sequence, sequence % len(clip), arrival_ps,
                            arrival_ps + playout_ps if fps else None, picture))
    return jobs


def schedule(jobs, private_stages, stream_b_pause_ps):
    ready = [(job.arrival_ps, job) for job in jobs]
    for index, stage in enumerate(STAGES):
        lanes = [0, 0]
        eligible = []
        for ready_ps, job in ready:
            eligible_ps = ready_ps
            if stage == "decode_scale" and job.stream == 1:
                eligible_ps = max(eligible_ps, stream_b_pause_ps)
            eligible.append((eligible_ps, ready_ps, job))
        eligible.sort(key=lambda row: (row[0], row[1], row[2].sequence, row[2].stream))
        ready = []
        for eligible_ps, ready_ps, job in eligible:
            lane = job.stream if stage in private_stages else 0
            start_ps = max(eligible_ps, lanes[lane])
            fenced_ps = start_ps + job.picture.durations_ps[index]
            job.stage[stage] = {
                "ready_ps": ready_ps, "eligible_ps": eligible_ps, "start_ps": start_ps,
                "fenced_ps": fenced_ps, "lane": lane,
            }
            lanes[lane] = fenced_ps
            ready.append((fenced_ps, job))


def peak_backlog(jobs):
    change = [(job.arrival_ps, 1) for job in jobs] + [(job.completion_ps, -1) for job in jobs]
    peak = outstanding = 0
    for _, direction in sorted(change):
        outstanding += direction
        peak = max(peak, outstanding)
    return peak


def summarize(jobs, clips, stream_b_pause_ps):
    ordered = sorted(jobs, key=lambda job: job.completion_ps)
    late = [max(0, job.completion_ps - job.deadline_ps) for job in ordered if job.deadline_ps is not None]
    streams = []
    for stream, clip in enumerate(clips):
        completions = [job for job in ordered if job.stream == stream]
        for sequence, job in enumerate(completions):
            source = clip[sequence % len(clip)]
            if job.sequence != sequence or job.picture.av1_sha256 != source.av1_sha256:
                raise RuntimeError(f"Model completion order or identity mismatch on stream {stream}")
        expected = sum(job.stream == stream for job in jobs)
        if len(completions) != expected:
            raise RuntimeError(f"Missing modeled completions on stream {stream}")
        streams.append({"stream": stream, "completed": len(completions),
                        "peak_backlog": peak_backlog(completions),
                        "minimum_latency_ms": to_ms(min(x.completion_ps - x.arrival_ps for x in completions)),
                        "maximum_latency_ms": to_ms(max(x.completion_ps - x.arrival_ps for x in completions))})
    completion_window = ordered[-1].completion_ps - ordered[0].completion_ps
    encoder_intervals = sorted((job.stage["av1"]["start_ps"], job.stage["av1"]["fenced_ps"]) for job in jobs)
    last_encoder_fence = earlier_encoder_in_flight = 0
    for start, end in encoder_intervals:
        earlier_encoder_in_flight += start < last_encoder_fence
        last_encoder_fence = max(last_encoder_fence, end)
    return {
        "completed": len(jobs), "late": sum(value > 0 for value in late) if late else None,
        "maximum_lateness_ms": to_ms(max(late)) if late else None,
        "elapsed_to_last_fence_ms": to_ms(ordered[-1].completion_ps),
        "completions_per_second_first_to_last": (len(jobs) - 1) * PS_PER_SECOND / completion_window
        if completion_window else None,
        "encoder_starts_with_previous_job_in_flight": earlier_encoder_in_flight,
        "maximum_eligible_wait_ms": {
            stage: to_ms(max(job.stage[stage]["start_ps"] - job.stage[stage]["eligible_ps"] for job in jobs))
            for stage in STAGES
        },
        "model_stream_a_decode_starts_during_b_pause": sum(
            job.stream == 0 and job.stage["decode_scale"]["start_ps"] < stream_b_pause_ps for job in jobs
        ),
        "minimum_ddr_payload_bytes": {
            "upload": sum(x.picture.compressed_bytes for x in jobs),
            "compressed_decode_read": sum(x.picture.compressed_bytes for x in jobs),
            "scaled_yuv_write": len(jobs) * 1920 * 1080 * 3 // 2,
            "scaled_yuv_read": len(jobs) * 1920 * 1080 * 3 // 2,
            "av1_write": sum(x.picture.av1_bytes for x in jobs),
            "av1_download": sum(x.picture.av1_bytes for x in jobs),
        },
        "streams": streams,
    }


def job_record(job):
    return {
        "stream": job.stream, "sequence": job.sequence, "source_frame": job.source_frame,
        "nominal_source_pts": job.source_frame, "nominal_source_time_base": "1/30",
        "arrival_ps": job.arrival_ps, "deadline_ps": job.deadline_ps,
        "completion_ps": job.completion_ps, "oracle_av1_sha256": job.picture.av1_sha256,
        "stages": job.stage,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path, nargs="+", help="one or two matched donor result.json files")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=12)
    parser.add_argument("--playout-ms", type=int, default=70)
    parser.add_argument("--stream-b-pause-ms", type=int, default=45)
    args = parser.parse_args()
    if len(args.trace) not in (1, 2) or args.repeats < 1 or args.playout_ms < 1 or args.stream_b_pause_ms < 0:
        parser.error("supply one or two traces and positive repeat/playout counts")
    clips, metadata = zip(*(load_trace(path.resolve()) for path in args.trace))
    for peer in metadata[1:]:
        if peer["clocks_mhz"] != metadata[0]["clocks_mhz"] or peer["ddr_delays_ns"] != metadata[0]["ddr_delays_ns"]:
            parser.error("traces must use identical clocks and memory delays")
        if peer["capture_sha256"] == metadata[0]["capture_sha256"]:
            parser.error("use different clips for the two stream slots")
    cases = [("single_40", clips[:1], 40, False, 0, "shared")]
    if len(clips) == 2:
        for architecture in ARCHITECTURES:
            cases.append(("capacity", clips, 0, False, 0, architecture))
            for fps in (30, 40):
                cases.append(("simultaneous", clips, fps, False, 0, architecture))
                cases.append(("staggered", clips, fps, True, 0, architecture))
                if args.stream_b_pause_ms:
                    cases.append(("stall_b", clips, fps, False, args.stream_b_pause_ms, architecture))
    report = {
        "scope": "Scheduling projection from isolated donor RTL service times with recorded hashes as identity tags",
        "assumptions": [
            "Serial service within each lane with full stage pipelining across lanes and unlimited descriptor queues.",
            "Trace DDR delays are baked into service times. Extra DDR contention and credit limits are excluded.",
            "Per-frame hashes tag archived encoded units. Scheduling generates no new bitstream.",
            "Annex-B/OBU fixture traces carry no container PTS. Source frame indices remain at nominal 1/30 time base.",
        ],
        "playout_ms": args.playout_ms, "repeated_fixture_loops": args.repeats, "source_traces": metadata,
        "cases": [],
    }
    for name, inputs, fps, stagger, pause_ms, architecture in cases:
        jobs = make_jobs(inputs, fps, args.repeats, stagger, args.playout_ms * PS_PER_MS)
        schedule(jobs, ARCHITECTURES[architecture], pause_ms * PS_PER_MS)
        result = summarize(jobs, inputs, pause_ms * PS_PER_MS)
        report["cases"].append({"test": name, "architecture": architecture, "fps_per_stream": fps or None,
                                "pause_stream_b_until_ms": pause_ms, **result, "frames": [job_record(x) for x in jobs]})
        rate = result["completions_per_second_first_to_last"]
        rate_text = f"{rate:6.2f}" if rate is not None else "   n/a"
        print(f"{name:12s} {architecture:27s} {fps:2d} fps/stream  "
              f"{rate_text} completions/s  late={result['late']}")
    args.output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
