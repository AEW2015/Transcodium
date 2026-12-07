#!/usr/bin/env python3
"""Replay ordered picture admission using a native packet telemetry snapshot."""

import argparse
import itertools
import json
from pathlib import Path
from statistics import mean


def elapsed(start, end):
    return (end - start) & 0xFFFFFFFF


def replay(stages, slots, codec_interval, arrival_period, pictures, clock):
    ingress_end = 0
    next_codec_start = 0
    codec_ends = []
    completions = []
    latencies = []
    for index, (ingress, codec, egress) in enumerate(itertools.islice(itertools.cycle(stages), pictures)):
        released = index * arrival_period
        admission = completions[index - slots] if index >= slots else 0
        ingress_end = max(released, admission, ingress_end) + ingress
        # Both configurations retain two in-flight codec pictures.
        surface_ready = codec_ends[-2] if len(codec_ends) >= 2 else 0
        codec_start = max(ingress_end, next_codec_start, surface_ready)
        next_codec_start = codec_start + codec_interval
        codec_end = max(codec_start + codec, codec_ends[-1] if codec_ends else 0)
        codec_ends.append(codec_end)
        completed = max(codec_end, completions[-1] if completions else 0) + egress
        completions.append(completed)
        latencies.append(completed - released)

    warmup = 8
    return {
        "packet_slots": slots,
        "codec_interval_ms": codec_interval * 1000 / clock,
        "steady_fps": clock * (pictures - 1 - warmup) / (completions[-1] - completions[warmup]),
        "max_release_to_publish_ms": max(latencies) * 1000 / clock if arrival_period else None,
        "publish_backlog_growth_ms": (latencies[-1] - latencies[warmup]) * 1000 / clock
        if arrival_period else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="telemetry-raw.json collected after a native capture")
    parser.add_argument("--pictures", type=int, default=120)
    parser.add_argument("--fps", type=float, default=30)
    args = parser.parse_args()
    if args.pictures < 12 or args.fps <= 0:
        parser.error("use at least 12 pictures and a positive target cadence")

    snapshot = json.loads(args.snapshot.read_text())
    header = snapshot["header"]
    slots = sorted(snapshot["slots"], key=lambda slot: slot[0])
    if (len(header) != 8 or header[:2] != [0x54505131, 1] or header[4] <= 0
            or header[6] != 2 or len(slots) != 2 or any(len(slot) != 32 for slot in slots)
            or [slot[0] for slot in slots] != [header[2] - 1, header[2]]
            or any(slot[1] != header[3] or slot[3] & 0xFFFF != 0xFF00 for slot in slots)):
        parser.error("expected two successful consecutive native packet telemetry records")
    clock = header[4]
    stages = [
        (elapsed(slot[7], slot[8]), elapsed(slot[9], slot[10]), elapsed(slot[11], slot[13]))
        for slot in slots
    ]
    target_period = round(clock / args.fps)
    observed_interval = elapsed(slots[0][9], slots[1][9])
    scenarios = {
        "unchanged_codec_start_interval": observed_interval,
        "codec_can_start_at_target_period": target_period,
        "codec_limited_only_by_two_surfaces": 0,
    }
    print(json.dumps({
        "target_fps": args.fps,
        "native_sample": {
            "input_bytes": [slot[4] for slot in slots],
            "mean_ingress_ms": mean(stage[0] for stage in stages) * 1000 / clock,
            "mean_codec_ms": mean(stage[1] for stage in stages) * 1000 / clock,
            "mean_egress_ms": mean(stage[2] for stage in stages) * 1000 / clock,
            "last_observed_completion_gap_ms": elapsed(slots[0][13], slots[1][13]) * 1000 / clock,
        },
        "scenarios": {
            name: {
                "unpaced": [replay(stages, depth, interval, 0, args.pictures, clock) for depth in (2, 3)],
                "paced": [replay(stages, depth, interval, target_period, args.pictures, clock)
                          for depth in (2, 3)],
            }
            for name, interval in scenarios.items()
        },
    }, indent=2))


if __name__ == "__main__":
    main()
