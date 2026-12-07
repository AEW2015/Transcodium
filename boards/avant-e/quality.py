#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Check Avant-E 1080p30 reconstruction or matched-rate delivery quality offline."""

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from statistics import mean
import subprocess
import sys
from tempfile import TemporaryDirectory


WIDTH, HEIGHT, FPS = 1920, 1080, 30
FRAME_BYTES = WIDTH * HEIGHT * 3 // 2
VMAF_MODEL = "vmaf_v0.6.1neg"
FORMAT = {"av1": "obu", "avc": "h264", "hevc": "hevc"}


def run(*args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True).stdout


def frame_count(path):
    frames, tail = divmod(path.stat().st_size, FRAME_BYTES)
    if not frames or tail:
        raise ValueError(f"{path} must contain whole nonempty 1920x1080 8-bit 4:2:0 frames")
    return frames


def same_extent(path, expected):
    actual = frame_count(path)
    if actual != expected:
        raise ValueError(f"{path} contains {actual} frames, expected {expected}")


def digest(path):
    checksum = sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def fidelity(ffmpeg, actual, reference, pixel_format):
    raw = ("-f", "rawvideo", "-pixel_format", pixel_format,
           "-video_size", f"{WIDTH}x{HEIGHT}", "-framerate", str(FPS))
    result = {}
    for metric, pattern in (
        ("psnr_db", r"PSNR y:(\S+) u:(\S+) v:(\S+) average:(\S+)"),
        ("ssim", r"SSIM Y:([\d.]+).* U:([\d.]+).* V:([\d.]+).* All:([\d.]+)"),
    ):
        filter_name = "psnr" if metric == "psnr_db" else "ssim"
        log = run(ffmpeg, "-nostdin", "-hide_banner", "-filter_complex_threads", "2",
                  *raw, "-i", str(actual), *raw, "-i", str(reference),
                  "-filter_complex", f"[0:v]format=yuv420p[a];[1:v]format=yuv420p[b];"
                  f"[a][b]{filter_name}=shortest=1", "-f", "null", "-")
        summary = re.search(pattern, log)
        if not summary:
            raise ValueError(f"No {filter_name} summary from FFmpeg")
        result[metric] = {plane: ("inf" if value == "inf" else float(value))
                          for plane, value in zip(("y", "u", "v", "all"), summary.groups())}
    return result


def reconstruction(args, frames):
    same_extent(args.actual, frames)
    differing_samples = 0
    differing_frames = 0
    with args.actual.open("rb") as actual, args.reference.open("rb") as reference:
        for _ in range(frames):
            output, expected = actual.read(FRAME_BYTES), reference.read(FRAME_BYTES)
            if output != expected:
                differing_frames += 1
                differing_samples += sum(a != b for a, b in zip(output, expected))
    return {"actual_sha256": digest(args.actual), "different_frames": differing_frames,
            "different_samples": differing_samples, "pass": differing_samples == 0,
            **fidelity(args.ffmpeg, args.actual, args.reference, args.pixel_format)}


def score_stream(args, stream, workdir, frames):
    decoded = workdir / "decoded.yuv"
    log = workdir / "vmaf.json"
    container = FORMAT[args.codec]
    desc = json.loads(run(args.ffprobe, "-v", "error", "-f", container, "-select_streams", "v:0",
                          "-show_frames", "-show_entries", "frame=width,height,pix_fmt,interlaced_frame",
                          "-of", "json", str(stream)))["frames"]
    if len(desc) != frames:
        raise ValueError(f"{stream} contains {len(desc)} pictures, expected {frames}")
    if any((frame["width"], frame["height"], frame["pix_fmt"], frame["interlaced_frame"])
           != (WIDTH, HEIGHT, "yuv420p", 0) for frame in desc):
        raise ValueError(f"{stream} must decode to progressive 1920x1080 planar 8-bit 4:2:0")
    run(args.ffmpeg, "-nostdin", "-v", "error", "-xerror", "-y", "-f", container,
        "-i", str(stream), "-map", "0:v:0", "-fps_mode", "passthrough", "-c:v", "rawvideo",
        "-pix_fmt", "yuv420p", "-f", "rawvideo", str(decoded))
    same_extent(decoded, frames)
    run(args.vmaf, "--quiet", "--reference", str(args.reference), "--distorted", str(decoded),
        "--width", str(WIDTH), "--height", str(HEIGHT), "--pixel_format", "420", "--bitdepth", "8",
        "--model", f"version={VMAF_MODEL}", "--json", "--output", str(log))
    rows = json.loads(log.read_text())["frames"]
    if [row["frameNum"] for row in rows] != list(range(frames)):
        raise ValueError("VMAF did not score every frame in order")
    scores = sorted(row["metrics"]["vmaf"] for row in rows)
    if not all(math.isfinite(value) for value in scores):
        raise ValueError("VMAF reported a non-finite score")
    return {"stream_sha256": digest(stream), "kbps": stream.stat().st_size * 8 * FPS / frames / 1000,
            "vmaf_mean": mean(scores), "vmaf_p05": scores[math.ceil(frames * .05) - 1],
            **fidelity(args.ffmpeg, decoded, args.reference, "yuv420p")}


def delivery(args, frames):
    with TemporaryDirectory(prefix="avant-quality-") as scratch:
        workdir = Path(scratch)
        candidate = score_stream(args, args.candidate, workdir, frames)
        anchor = score_stream(args, args.anchor, workdir, frames)
    target = args.target_kbps
    rate_ok = (abs(candidate["kbps"] - target) <= .05 * target and
               abs(anchor["kbps"] - target) <= .05 * target and
               abs(candidate["kbps"] - anchor["kbps"]) <= .05 * anchor["kbps"])
    checks = {"matched_bitrate": rate_ok, "vmaf_mean_at_least_90": candidate["vmaf_mean"] >= 90,
              "vmaf_p05_at_least_80": candidate["vmaf_p05"] >= 80,
              "within_5_vmaf_of_anchor": candidate["vmaf_mean"] >= anchor["vmaf_mean"] - 5}
    return {"target_kbps": target, "codec": args.codec, "vmaf_model": VMAF_MODEL,
            "vmaf_version": run(args.vmaf, "--version").strip(),
            "candidate": candidate, "software_anchor": anchor, "checks": checks,
            "pass": all(checks.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    modes = parser.add_subparsers(dest="mode", required=True)
    exact = modes.add_parser("reconstruction", help="compare stock-decoded pixels with an exact oracle")
    exact.add_argument("reference", type=Path)
    exact.add_argument("actual", type=Path)
    exact.add_argument("--pixel-format", choices=("nv12", "yuv420p"), default="nv12")
    lossy = modes.add_parser("delivery", help="score elementary streams against a planar yuv420p source")
    lossy.add_argument("reference", type=Path)
    lossy.add_argument("candidate", type=Path)
    lossy.add_argument("anchor", type=Path)
    lossy.add_argument("--codec", choices=FORMAT, required=True)
    lossy.add_argument("--target-kbps", type=int, required=True)
    lossy.add_argument("--ffprobe", default="ffprobe")
    lossy.add_argument("--vmaf", default="vmaf")
    args = parser.parse_args()
    if args.mode == "delivery" and args.target_kbps <= 0:
        parser.error("--target-kbps must be positive")
    try:
        frames = frame_count(args.reference)
        result = reconstruction(args, frames) if args.mode == "reconstruction" else delivery(args, frames)
        print(json.dumps({"mode": args.mode, "frames": frames, "fps": FPS,
                          "geometry": f"{WIDTH}x{HEIGHT}", "reference_sha256": digest(args.reference),
                          "ffmpeg_version": run(args.ffmpeg, "-version").splitlines()[0],
                          **result}, indent=2, allow_nan=False))
    except subprocess.CalledProcessError as error:
        print(error.output.strip() or str(error), file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError) as error:
        print(str(error), file=sys.stderr)
        return 2
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
