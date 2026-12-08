#!/usr/bin/env python3
"""Compare AV1 quantizers on contiguous early, middle and late mixer windows."""

import argparse
import json
from pathlib import Path
import re
from statistics import mean
import subprocess
import sys

from run_stripe_quality import FRAME_BYTES, digest


HERE = Path(__file__).resolve().parent
WINDOWS = ((0, 6), (148, 154), (239, 245))
FAST_WRITER_SHA = "41354a6acdf1446298f26306e38bb6d2e9f18a64dfcb68006667d550d7cc0595"


def write(path, record):
    path.write_text(json.dumps(record, indent=2) + "\n")


def score(source, capture, profile, output, ffmpeg, count):
    subprocess.run([sys.executable, HERE / "score_captured_stripe.py", source, capture, profile, output,
                    "--frames", str(count), "--ffmpeg", ffmpeg], check=True)


def hardest_windows(result):
    frames = result["frame_quality"]
    if [row["frame"] for row in frames] != list(range(300)):
        raise ValueError("the q117 control must contain every original VMAF value")
    worst_cycle = max(result["packets"], key=lambda row: row["stripe_release_cycles"])["frame"]
    largest = max(result["packets"], key=lambda row: row["bytes"])["frame"]
    slow = min(max(0, worst_cycle - 3), 294)
    large = min(max(0, largest - 1), 297)
    windows = [(slow, slow + 6)]
    if largest not in range(slow, slow + 6):
        if large + 3 > slow and large < slow + 6:
            windows = [(min(large, slow), max(large + 3, slow + 6))]
        else:
            windows.append((large, large + 3))
    ranked = sorted((mean(row["vmaf"] for row in frames[start:start + 6]), start) for start in range(295))
    for _ in range(2):
        _, start = next((score, start) for score, start in ranked
                        if all(start + 6 <= left or start >= right for left, right in windows))
        windows.append((start, start + 6))
    return sorted(windows)


def prepare(args):
    result = json.loads(args.baseline_result.read_text())
    encoded = args.baseline_capture / "camera.av1.obu"
    if (result["retired_frames"] != 300 or result["qindex"] != (117 if args.hardest else 118)
            or result["source_sha256"] != digest(args.source) or result["encoded_sha256"] != digest(encoded)
            or args.source.stat().st_size != FRAME_BYTES * 300):
        raise ValueError("expected the complete mixer control and its original 300 scaler surfaces")
    rows = [tuple(map(int, line.split())) for line in (args.baseline_capture / "packets.log").read_text().splitlines()
            if re.fullmatch(r"\d+(?: \d+)*", line)]
    if (len(rows) != 300 or any(row[0] != index or row[1] != info["bytes"]
                               for index, (row, info) in enumerate(zip(rows, result["packets"], strict=True)))):
        raise ValueError("the baseline packet trace differs from its score receipt")
    offsets = [0]
    for row in rows:
        offsets.append(offsets[-1] + row[1])
    if offsets[-1] != encoded.stat().st_size:
        raise ValueError("the baseline trace does not account for every AV1 byte")

    windows = hardest_windows(result) if args.hardest else WINDOWS
    frames = [index for start, end in windows for index in range(start, end)]
    output = args.output
    output.mkdir()
    source_window, stream = output / "sample.nv12", output / "camera.av1.obu"
    with args.source.open("rb") as source, encoded.open("rb") as reference:
        with source_window.open("wb") as nv12, stream.open("wb") as av1, (output / "packets.log").open("w") as log:
            for sample, index in enumerate(frames):
                source.seek(index * FRAME_BYTES)
                nv12.write(source.read(FRAME_BYTES))
                reference.seek(offsets[index])
                av1.write(reference.read(rows[index][1]))
                print(sample, *rows[index][1:], file=log)

    metadata = {"source_sha256": result["source_sha256"], "sample_sha256": digest(source_window),
                "baseline_result_sha256": digest(args.baseline_result), "sample_baseline_obu_sha256": digest(stream),
                "window_bounds_exclusive": windows, "original_source_picture_indices": frames}
    write(output / "sample.json", metadata)
    profile = output / "baseline-sample-profile.json"
    write(profile, {**result, "source_sha256": metadata["sample_sha256"]})
    score(source_window, output, profile, output / "baseline-score", args.ffmpeg, len(frames))


def replay(args):
    manifest = args.windows / "sample.json"
    source = args.windows / "sample.nv12"
    metadata = json.loads(manifest.read_text())
    profile = json.loads(args.model_receipt.read_text())
    windows = metadata["window_bounds_exclusive"]
    frames = [index for start, end in windows for index in range(start, end)]
    if (not frames or frames != sorted(set(frames)) or frames[0] < 0 or frames[-1] >= 300
            or metadata["original_source_picture_indices"] != frames or metadata["sample_sha256"] != digest(source)
            or source.stat().st_size != FRAME_BYTES * len(frames)
            or profile["source_sha256"] != metadata["source_sha256"]
            or profile["staged_range_writer_sha256"] != FAST_WRITER_SHA):
        raise ValueError("the mixer windows and pinned interval writer must match the measured candidate")

    args.output.mkdir()
    camera = args.output / "camera.av1.obu"
    with (args.output / "packets.log").open("w") as log:
        subprocess.run([args.model, source, camera, str(len(frames)), "38", "4"],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    profile_path = args.output / "profile.json"
    write(profile_path, {**profile, "source_sha256": metadata["sample_sha256"],
                         "source_window_receipt_sha256": digest(manifest),
                         "full_source_sha256": metadata["source_sha256"]})
    score(source, args.output, profile_path, args.output / "score", args.ffmpeg, len(frames))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    stage = commands.add_parser("prepare")
    for name in ("source", "baseline_capture", "baseline_result", "output"):
        stage.add_argument(name, type=Path)
    stage.add_argument("--hardest", action="store_true", help="pair two hard q117 VMAF windows with packet and cycle stress")
    candidate = commands.add_parser("replay")
    for name in ("model", "model_receipt", "windows", "output"):
        candidate.add_argument(name, type=Path)
    for command in (stage, candidate):
        command.add_argument("--ffmpeg", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args)
    else:
        replay(args)


if __name__ == "__main__":
    main()
