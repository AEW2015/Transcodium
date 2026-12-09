#!/usr/bin/env python3
"""Check one SDR 1080p clip against the SCU200 demo quality gate."""

import argparse
import json
import math
from fractions import Fraction
from itertools import accumulate
from pathlib import Path
from statistics import fmean


def read_vmaf(path, expected_frames):
    report = json.loads(path.read_text())
    version = report["version"]
    if not isinstance(version, str) or not version:
        raise ValueError(f"{path} has no VMAF version")
    frames = report["frames"]
    if len(frames) != expected_frames:
        raise ValueError(f"{path} has {len(frames)} frames, expected {expected_frames}")
    scores = []
    for index, frame in enumerate(frames):
        score = float(frame["metrics"]["vmaf"])
        if frame["frameNum"] != index or not math.isfinite(score) or not 0 <= score <= 100:
            raise ValueError(f"{path} has an invalid frame index or score at row {index}")
        scores.append(score)
    return version, scores


def evaluate(candidate, software, candidate_bytes, software_bytes, rate, budget):
    duration = len(candidate) / rate
    candidate_mbps = candidate_bytes * 8 / duration / 1_000_000
    software_mbps = software_bytes * 8 / duration / 1_000_000
    mean = fmean(candidate)
    fifth_percentile = sorted(candidate)[math.ceil(len(candidate) * 0.05) - 1]
    software_mean = fmean(software)
    window = min(len(candidate), math.ceil(rate))
    prefix = list(accumulate(candidate, initial=0.0))
    worst_mean, worst_start = min(
        ((prefix[start + window] - prefix[start]) / window, start)
        for start in range(len(candidate) - window + 1)
    )
    checks = {
        "bitrate_budget": candidate_mbps <= budget * 1.05,
        "matched_software_bitrate": abs(software_bytes - candidate_bytes) <= candidate_bytes * 0.05,
        "clip_mean_vmaf": mean >= 85,
        "frame_p05_vmaf": fifth_percentile >= 75,
        "gap_to_software_vmaf": software_mean - mean <= 5,
    }
    return {
        "result": "PASS" if all(checks.values()) else "FAIL",
        "frames": len(candidate),
        "fps": rate,
        "target_mbps": budget,
        "candidate_mbps": candidate_mbps,
        "software_mbps": software_mbps,
        "candidate_mean_vmaf": mean,
        "candidate_p05_vmaf": fifth_percentile,
        "candidate_worst_window_vmaf": worst_mean,
        "candidate_worst_window_start_frame": worst_start,
        "candidate_worst_window_frames": window,
        "software_mean_vmaf": software_mean,
        "checks": checks,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path, help="candidate per-frame libvmaf JSON")
    parser.add_argument("software", type=Path, help="matched-bitrate software per-frame libvmaf JSON")
    parser.add_argument("--candidate-bytes", type=int, required=True, help="candidate elementary video bytes")
    parser.add_argument("--software-bytes", type=int, required=True, help="same-codec software elementary video bytes")
    parser.add_argument("--frames", type=int, required=True, help="number of separately verified source frames")
    parser.add_argument("--fps", type=Fraction, required=True)
    parser.add_argument("--target-mbps", type=float, required=True)
    args = parser.parse_args()
    if min(args.candidate_bytes, args.software_bytes, args.frames, args.fps) <= 0:
        parser.error("byte counts, frames and fps must be positive")
    if not math.isfinite(args.target_mbps) or args.target_mbps <= 0:
        parser.error("target Mbps must be finite and positive")
    try:
        version, candidate = read_vmaf(args.candidate, args.frames)
        software_version, software = read_vmaf(args.software, args.frames)
        if version != software_version:
            raise ValueError(f"VMAF versions differ: {version} and {software_version}")
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.error(str(error))
    report = evaluate(candidate, software, args.candidate_bytes, args.software_bytes,
                      float(args.fps), args.target_mbps)
    report["vmaf_version"] = version
    print(json.dumps(report, indent=2))
    return int(report["result"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
