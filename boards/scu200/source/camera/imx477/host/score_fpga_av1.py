#!/usr/bin/env python3
"""Validate matched FPGA AV1 frames and score a fixed VMAF model."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
from fractions import Fraction
from itertools import accumulate
from statistics import fmean

MODEL = "vmaf_v0.6.1"
IVF_HEADER = struct.Struct("<4sHH4sHHIIII")
IVF_FRAME = struct.Struct("<IQ")


def integer(value, name, minimum=0):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return value


def file_hash(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def validate_manifest(manifest_path):
    data = json.loads(manifest_path.read_text())
    if data["schema_version"] != 1 or data["pixel_format"] != "yuv420p":
        raise ValueError("Expected schema_version 1 with planar 8-bit yuv420p")
    if not isinstance(data["clip_id"], str) or not data["clip_id"].strip():
        raise ValueError("clip_id must be a nonempty string")
    if data["split"] not in ("tuning", "acceptance"):
        raise ValueError("split must be tuning or acceptance")
    if data.get("capture_mode") not in (None, "paired", "replay"):
        raise ValueError("capture_mode must be paired or replay when supplied")
    if not isinstance(data.get("image_sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", data["image_sha256"]):
        raise ValueError("image_sha256 must identify the programmed PDI")
    qindex = integer(data["qindex"], "qindex", 1)
    if qindex > 255:
        raise ValueError("qindex must fit the AV1 qindex range")
    if data["color"] != {"matrix": "bt709", "range": "limited"}:
        raise ValueError("Expected BT.709 limited-range encoder input")
    width, height, coded_width, coded_height = (
        integer(data[key], key, 2)
        for key in ("visible_width", "visible_height", "coded_width", "coded_height")
    )
    if any(value % 2 for value in (width, height, coded_width, coded_height)):
        raise ValueError("I420 dimensions must be even")
    if width > coded_width or height > coded_height:
        raise ValueError("Visible dimensions exceed the coded frame")
    rate = data["fps"]
    fps = Fraction(integer(rate["numerator"], "fps numerator", 1),
                   integer(rate["denominator"], "fps denominator", 1))
    frames = data["frames"]
    if not isinstance(frames, list) or not frames:
        raise ValueError("The manifest contains no matched frames")
    reference = (manifest_path.parent / data["reference_path"]).resolve(strict=True)
    av1 = (manifest_path.parent / data["av1_path"]).resolve(strict=True)
    frame_bytes = coded_width * coded_height * 3 // 2
    if reference.stat().st_size != frame_bytes * len(frames):
        raise ValueError("The raw reference size does not match the manifest")
    total_bytes = 0
    peak_bytes = 0
    last_id = last_time = None
    with av1.open("rb") as source:
        header = source.read(IVF_HEADER.size)
        if len(header) != IVF_HEADER.size:
            raise ValueError("IVF header is truncated")
        magic, version, header_size, fourcc, ivf_width, ivf_height, ivf_rate, scale, count, _ = IVF_HEADER.unpack(header)
        if (magic, version, header_size, fourcc) != (b"DKIF", 0, 32, b"AV01"):
            raise ValueError("Expected a version 0 AV1 IVF header")
        if (ivf_width, ivf_height) != (coded_width, coded_height):
            raise ValueError("IVF geometry differs from the manifest")
        if not scale or Fraction(ivf_rate, scale) != fps or count != len(frames):
            raise ValueError("IVF timebase or frame count differs from the manifest")
        ivf_size = av1.stat().st_size
        for index, entry in enumerate(frames):
            frame_id = integer(entry["frame_id"], f"frame {index} ID")
            raw_id = integer(entry["reference_frame_id"], f"reference frame {index} ID")
            av1_id = integer(entry["av1_frame_id"], f"AV1 frame {index} ID")
            if frame_id != raw_id or frame_id != av1_id:
                raise ValueError(f"Reference and AV1 frame IDs differ at frame {index}")
            if last_id is not None and frame_id <= last_id:
                raise ValueError(f"Frame ID is duplicated or out of order at frame {index}")
            if integer(entry["reference_offset"], "reference offset") != index * frame_bytes:
                raise ValueError(f"Reference frame offset differs at frame {index}")
            pts = integer(entry["pts"], f"frame {index} PTS")
            if index and pts != frames[index - 1]["pts"] + 1:
                raise ValueError(f"Nonconsecutive IVF presentation timestamp at frame {index}")
            now = float(entry["completion_time_s"])
            if not math.isfinite(now) or now < 0 or (last_time is not None and now <= last_time):
                raise ValueError(f"Invalid completion time at frame {index}")
            frame_header = source.read(IVF_FRAME.size)
            if len(frame_header) != IVF_FRAME.size:
                raise ValueError(f"IVF frame {index} header is truncated")
            length, timestamp = IVF_FRAME.unpack(frame_header)
            if not length or length != integer(entry["av1_packet_bytes"], "packet bytes", 1) or timestamp != pts:
                raise ValueError(f"IVF packet length or timestamp differs at frame {index}")
            if length > ivf_size - source.tell():
                raise ValueError(f"IVF frame {index} payload is truncated")
            source.seek(length, 1)
            total_bytes += length
            peak_bytes = max(peak_bytes, length)
            last_id, last_time = frame_id, now
        if source.tell() != ivf_size:
            raise ValueError("IVF contains unreported bytes or packets")
    return data, reference, av1, fps, total_bytes, peak_bytes


def crop_i420(source, output, width, height, coded_width, coded_height, count):
    with source.open("rb") as inp, output.open("wb") as out:
        for _ in range(count):
            for plane in range(3):
                divisor = 1 if plane == 0 else 2
                coded_w, coded_h = coded_width // divisor, coded_height // divisor
                visible_w, visible_h = width // divisor, height // divisor
                for y in range(coded_h):
                    row = inp.read(coded_w)
                    if len(row) != coded_w:
                        raise ValueError("Reference frame is truncated")
                    if y < visible_h:
                        out.write(row[:visible_w])


def ffmpeg_command():
    direct = shutil.which("ffmpeg")
    if direct:
        return [direct]
    if shutil.which("docker"):
        return ["docker", "run", "--rm", "-i", "--network", "none",
                "--user", f"{os.getuid()}:{os.getgid()}", "--entrypoint", "ffmpeg",
                "scu200-fpga:2026.2"]
    raise FileNotFoundError("Neither ffmpeg nor the SCU200 Docker runtime was found")


def find_vmaf():
    binary = shutil.which("vmaf")
    local = Path(__file__).resolve().parents[3] / "work/av1-encode-sim/vmaf"
    if binary:
        return binary
    if local.is_file():
        return str(local)
    raise FileNotFoundError("Install vmaf on PATH or disable VMAF for live preview")


def score(manifest_path, output):
    data, reference, av1, fps, total_bytes, peak_bytes = validate_manifest(manifest_path)
    reference_digest = file_hash(reference)
    if "reference_sha256" in data and data["reference_sha256"] != reference_digest:
        raise ValueError("Reference checksum differs from the manifest")
    width, height = data["visible_width"], data["visible_height"]
    coded_width, coded_height = data["coded_width"], data["coded_height"]
    frames = data["frames"]
    output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="scu200-vmaf-") as scratch:
        temp = Path(scratch)
        ref = temp / "reference.yuv"
        decoded = temp / "decoded.yuv"
        crop_i420(reference, ref, width, height, coded_width, coded_height, len(frames))
        command = ffmpeg_command() + [
            "-nostdin", "-v", "error", "-xerror", "-f", "ivf", "-c:v", "libdav1d",
            "-threads", "2", "-i", "pipe:0", "-map", "0:v:0",
            "-vf", f"crop={width}:{height}:0:0:exact=1", "-pix_fmt", "yuv420p",
            "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"
        ]
        with av1.open("rb") as source, decoded.open("wb") as target:
            result = subprocess.run(command, stdin=source, stdout=target, stderr=subprocess.PIPE)
        (output / "decode.log").write_bytes(result.stderr)
        if result.returncode:
            raise RuntimeError(f"AV1 decoder failed with exit code {result.returncode}; see decode.log")
        if decoded.stat().st_size != width * height * 3 // 2 * len(frames):
            raise ValueError("Decoded frame count or pixel format differs from the manifest")
        binary = find_vmaf()
        probe = subprocess.run([binary, "--version"], check=True, text=True, capture_output=True)
        version = (probe.stdout or probe.stderr).strip()
        if not version:
            raise RuntimeError("VMAF returned an empty version string")
        result = subprocess.run([
            binary, "-q", "-r", str(ref), "-d", str(decoded), "-w", str(width),
            "-h", str(height), "-p", "420", "-b", "8", "--threads", "2", "--json",
            "--model", f"version={MODEL}", "-o", str(output / "vmaf.json")
        ], text=True, capture_output=True)
        (output / "vmaf.log").write_text(result.stdout + result.stderr)
        if result.returncode:
            raise RuntimeError(f"VMAF failed with exit code {result.returncode}; see vmaf.log")
    report = json.loads((output / "vmaf.json").read_text())
    if report.get("version") != version:
        raise ValueError("VMAF report version differs from the scoring binary")
    if len(report["frames"]) != len(frames):
        raise ValueError("VMAF did not score every matched frame")
    scores = []
    for index, item in enumerate(report["frames"]):
        value = float(item["metrics"]["vmaf"])
        if item["frameNum"] != index or not math.isfinite(value) or not 0 <= value <= 100:
            raise ValueError(f"Invalid VMAF frame or score at {index}")
        scores.append(value)
    window = min(len(scores), math.ceil(fps))
    prefix = list(accumulate(scores, initial=0.0))
    worst, worst_index = min(((prefix[i + window] - prefix[i]) / window, i)
                             for i in range(len(scores) - window + 1))
    times = [float(item["completion_time_s"]) for item in frames]
    elapsed = times[-1] - times[0]
    measured_fps = (len(frames) - 1) / elapsed if elapsed else None
    gaps = [1000 * (end - start) for start, end in zip(times, times[1:])]
    identifiers = json.dumps([[frame["frame_id"], frame["pts"]] for frame in frames],
                             separators=(",", ":")).encode()
    summary = {
        "schema_version": 1,
        "clip_id": data["clip_id"], "split": data["split"], "qindex": data["qindex"],
        "capture_mode": data.get("capture_mode"),
        "source_manifest": str(manifest_path.resolve()),
        "reference_sha256": reference_digest, "av1_sha256": file_hash(av1),
        "matched_frame_ids_sha256": hashlib.sha256(identifiers).hexdigest(),
        "image_sha256": data["image_sha256"],
        "model": MODEL, "vmaf_tool_version": version,
        "dimensions": [width, height], "frames": len(frames),
        "fps": {"numerator": fps.numerator, "denominator": fps.denominator},
        "captured_fps": measured_fps,
        "av1_payload_bytes": total_bytes, "peak_frame_bytes": peak_bytes,
        "av1_mbps_at_nominal_fps": 8 * total_bytes * float(fps) / len(frames) / 1e6,
        "av1_mbps_measured": (8 * sum(item["av1_packet_bytes"] for item in frames[1:])
                               / elapsed / 1e6 if elapsed else None),
        "mean_vmaf": fmean(scores),
        "p05_vmaf": sorted(scores)[math.ceil(len(scores) * 0.05) - 1],
        "worst_one_second_vmaf": worst,
        "worst_window_start_frame": worst_index,
        "worst_window_start_frame_id": frames[worst_index]["frame_id"],
        "worst_window_frames": window,
        "maximum_frame_gap_ms": max(gaps) if gaps else None,
        "frame_gaps_above_50ms": sum(gap > 50 for gap in gaps),
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def sweep(summaries, min_capture_fps=None):
    if min_capture_fps is not None and (not math.isfinite(min_capture_fps) or min_capture_fps <= 0):
        raise ValueError("Minimum diagnostic capture FPS must be a positive finite number")
    entries = [json.loads(path.read_text()) for path in summaries]
    if not entries:
        raise ValueError("Provide at least one score summary")
    seen = set()
    by_clip = {}
    by_quality = {}
    for entry in entries:
        key = entry["clip_id"], entry["qindex"]
        if key in seen:
            raise ValueError(f"Duplicate result for {key}")
        seen.add(key)
        clip_fingerprint = (
            entry["reference_sha256"], entry["matched_frame_ids_sha256"],
            entry["frames"], entry["split"], tuple(entry["dimensions"]),
            entry["fps"]["numerator"], entry["fps"]["denominator"], entry["model"],
            entry["vmaf_tool_version"]
        )
        if entry["clip_id"] in by_clip and by_clip[entry["clip_id"]] != clip_fingerprint:
            raise ValueError(f"Reference, geometry, frame count, or scoring version changed for {entry['clip_id']}")
        by_clip[entry["clip_id"]] = clip_fingerprint
        by_quality.setdefault(entry["qindex"], []).append(entry)
    acceptance = {entry["clip_id"] for entry in entries if entry["split"] == "acceptance"}
    candidates = []
    for qindex, values in sorted(by_quality.items(), reverse=True):
        valid = [item for item in values if item["split"] == "acceptance"]
        complete = bool(acceptance) and {item["clip_id"] for item in valid} == acceptance
        quality_pass = complete and all(item["mean_vmaf"] >= 90 for item in valid)
        throughput_pass = None
        if min_capture_fps is not None:
            throughput_pass = complete and all(item["captured_fps"] is not None and
                                               item["captured_fps"] >= min_capture_fps for item in valid)
        candidates.append({
            "qindex": qindex, "acceptance_clips_complete": complete,
            "quality_pass": quality_pass, "diagnostic_throughput_pass": throughput_pass,
            "mean_mbps": fmean(item["av1_mbps_at_nominal_fps"] for item in valid) if valid else None,
            "clips": values,
        })
    sweep_complete = {96, 88, 80} <= set(by_quality) and all(
        item["acceptance_clips_complete"] for item in candidates if item["qindex"] in (96, 88, 80)
    )
    passed = [item for item in candidates if item["quality_pass"] and
              item["diagnostic_throughput_pass"] is not False]
    winner = min(passed, key=lambda item: item["mean_mbps"])["qindex"] if passed and sweep_complete else None
    return {"model": MODEL, "acceptance_clips": sorted(acceptance),
            "min_diagnostic_capture_fps": min_capture_fps,
            "sweep_complete": sweep_complete, "provisional_winner_qindex": winner, "candidates": candidates,
            "note": "Selection requires independent timing, buffer-overflow and 20-minute hardware checks."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("score", help="validate and score a matched clip")
    one.add_argument("manifest", type=Path)
    one.add_argument("output", type=Path, help="new directory for score artifacts")
    many = sub.add_parser("sweep", help="combine candidate score summaries")
    many.add_argument("summaries", nargs="+", type=Path)
    many.add_argument("--output", type=Path, required=True)
    many.add_argument("--min-capture-fps", type=float,
                      help="optional FPS gate on paired or replay diagnostic captures")
    args = parser.parse_args()
    try:
        if args.command == "score":
            result = score(args.manifest, args.output.resolve())
        else:
            result = sweep(args.summaries, args.min_capture_fps)
            args.output.write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(2, f"score_fpga_av1: {error}\n")


if __name__ == "__main__":
    main()
