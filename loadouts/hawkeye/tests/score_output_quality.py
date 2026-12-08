#!/usr/bin/env python3
"""Measure matched, presentation-ordered 8-bit I420 output and reference clips."""

import argparse
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
from statistics import mean
import subprocess
from tempfile import TemporaryDirectory


GEOMETRIES = {"1080p": (1920, 1080), "1440p": (2560, 1440), "uhd": (3840, 2160)}


def sha256(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def frame_stats(path, count):
    rows = [dict(token.split(":", 1) for token in line.split() if ":" in token)
            for line in path.read_text().splitlines()]
    if [int(row["n"]) for row in rows] != list(range(1, count + 1)):
        raise ValueError(f"unexpected frame sequence in {path.name}")
    return rows


def distribution(values):
    ordered = sorted(values)
    return {"minimum": ordered[0], "p05": ordered[math.ceil(len(ordered) * 0.05) - 1],
            "mean": mean(values)}


def measure(ffmpeg, geometry, fps, decoded, reference, elementary_bytes):
    width, height = GEOMETRIES[geometry]
    frame_bytes = width * height * 3 // 2
    count, remainder = divmod(decoded.stat().st_size, frame_bytes)
    if not count or remainder or reference.stat().st_size != count * frame_bytes:
        raise ValueError("decoded and reference files must contain the same nonzero number of complete I420 frames")
    model = "vmaf_v0.6.1" if geometry == "1080p" else "vmaf_4k_v0.6.1"
    scale = "scale=3840:2160:flags=lanczos" if geometry == "1440p" else "null"
    source_args = ["-f", "rawvideo", "-pixel_format", "yuv420p", "-video_size", f"{width}x{height}",
                   "-framerate", str(fps)]
    graph = (
        "[0:v]split=3[a][b][c];[1:v]split=3[d][e][f];"
        "[a][d]psnr=stats_file=psnr.log:shortest=1:repeatlast=0[p];"
        "[b][e]ssim=stats_file=ssim.log:shortest=1:repeatlast=0[s];"
        f"[c]{scale}[c1];[f]{scale}[f1];"
        f"[c1][f1]libvmaf=model=version={model}:n_threads=1:log_fmt=json:"
        "log_path=vmaf.json:shortest=1:repeatlast=0[v]"
    )
    with TemporaryDirectory(prefix="hawkeye-quality-") as scratch:
        subprocess.run([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
                        "-filter_complex_threads", "1", *source_args, "-i", str(decoded),
                        *source_args, "-i", str(reference), "-filter_complex", graph,
                        "-map", "[p]", "-map", "[s]", "-map", "[v]", "-f", "null", "-"],
                       cwd=scratch, check=True)
        psnr = frame_stats(Path(scratch, "psnr.log"), count)
        ssim = frame_stats(Path(scratch, "ssim.log"), count)
        vmaf = json.loads(Path(scratch, "vmaf.json").read_text())
    if [frame["frameNum"] for frame in vmaf["frames"]] != list(range(count)):
        raise ValueError("unexpected VMAF frame sequence")

    pooled_psnr = {}
    frame_metrics = []
    for plane in "yuv":
        normalized_mse = mean(10 ** (-float(row[f"psnr_{plane}"]) / 10) for row in psnr)
        pooled_psnr[plane.upper()] = -10 * math.log10(normalized_mse) if normalized_mse else "inf"
    for i, frame in enumerate(vmaf["frames"]):
        frame_metrics.append({
            "frame": i,
            "psnr_db": {plane.upper(): "inf" if psnr[i][f"psnr_{plane}"] == "inf"
                        else float(psnr[i][f"psnr_{plane}"]) for plane in "yuv"},
            "ssim": {plane: float(ssim[i][plane]) for plane in ("Y", "U", "V", "All")},
            "vmaf": frame["metrics"]["vmaf"],
        })
    psnr_percentiles = {}
    for plane in "YUV":
        ordered = sorted((frame["psnr_db"][plane] for frame in frame_metrics), key=float)
        psnr_percentiles[plane] = {"minimum": ordered[0], "p05": ordered[math.ceil(count * 0.05) - 1]}
    version = subprocess.check_output([ffmpeg, "-version"], text=True).splitlines()[0]
    return {
        "geometry": [width, height],
        "frames": count,
        "playback_fps": str(fps),
        "elementary_bytes": elementary_bytes,
        "elementary_bits_per_second": float(elementary_bytes * 8 * fps / count)
        if elementary_bytes is not None else None,
        "pixel_format": "yuv420p",
        "decoded_sha256": sha256(decoded),
        "reference_sha256": sha256(reference),
        "ffmpeg_version": version,
        "ffmpeg_sha256": sha256(ffmpeg),
        "libvmaf_version": vmaf["version"],
        "vmaf_model": model,
        "vmaf_geometry": [1920, 1080] if geometry == "1080p" else [3840, 2160],
        "vmaf_1440p_scaler": "lanczos" if geometry == "1440p" else None,
        "pooled_psnr_db_yuv": pooled_psnr,
        "psnr_db_yuv_percentiles": psnr_percentiles,
        "ssim": {plane: distribution([frame["ssim"][plane] for frame in frame_metrics])
                 for plane in ("Y", "U", "V", "All")},
        "vmaf": distribution([frame["vmaf"] for frame in frame_metrics]),
        "frame_metrics": frame_metrics,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--geometry", choices=GEOMETRIES, required=True)
    parser.add_argument("--fps", type=Fraction, required=True)
    parser.add_argument("--decoded", type=Path, required=True)
    parser.add_argument("--independent-decoded", type=Path,
                        help="visible I420 from a second decoder to compare sample for sample")
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--elementary-bytes", type=int)
    parser.add_argument("--require-identical", action="store_true",
                        help="require every decoded sample to match the reference")
    parser.add_argument("--expect-decoded-sha256", help="require the frozen decoded picture hash")
    parser.add_argument("--min-vmaf-mean", type=float)
    parser.add_argument("--min-vmaf-p05", type=float)
    parser.add_argument("--min-duration", type=Fraction, help="minimum presentation duration in seconds")
    parser.add_argument("--max-elementary-bps", type=int)
    args = parser.parse_args()
    if args.fps <= 0 or (args.elementary_bytes is not None and args.elementary_bytes <= 0):
        parser.error("fps and elementary byte count must be positive")
    ffmpeg = shutil.which(args.ffmpeg)
    if ffmpeg is None:
        parser.error("an FFmpeg executable built with libvmaf is required")
    for floor in (args.min_vmaf_mean, args.min_vmaf_p05):
        if floor is not None and not 0 <= floor <= 100:
            parser.error("VMAF floors must be between 0 and 100 for the selected models")
    if args.max_elementary_bps is not None and (args.max_elementary_bps <= 0 or args.elementary_bytes is None):
        parser.error("a bitrate ceiling requires a positive limit and an elementary byte count")
    if args.min_duration is not None and args.min_duration <= 0:
        parser.error("minimum duration must be positive")
    try:
        result = measure(os.path.realpath(ffmpeg), args.geometry, args.fps, args.decoded.resolve(),
                         args.reference.resolve(), args.elementary_bytes)
        if args.independent_decoded is not None:
            result["independent_decoded_sha256"] = sha256(args.independent_decoded)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"quality measurement failed: {error}\n")
    checks = {}
    if args.independent_decoded is not None:
        checks["identical_independent_decodes"] = result["independent_decoded_sha256"] == result["decoded_sha256"]
    if args.require_identical:
        checks["identical_samples"] = result["reference_sha256"] == result["decoded_sha256"]
    if args.expect_decoded_sha256 is not None:
        checks["expected_decoded_sha256"] = result["decoded_sha256"] == args.expect_decoded_sha256
    if args.min_vmaf_mean is not None:
        checks["mean_vmaf"] = result["vmaf"]["mean"] >= args.min_vmaf_mean
    if args.min_vmaf_p05 is not None:
        checks["p05_vmaf"] = result["vmaf"]["p05"] >= args.min_vmaf_p05
    if args.min_duration is not None:
        duration = result["frames"] / args.fps
        result["presentation_duration_seconds"] = str(duration)
        result["minimum_duration_seconds"] = str(args.min_duration)
        checks["minimum_duration"] = duration >= args.min_duration
    if args.max_elementary_bps is not None:
        checks["elementary_bitrate"] = result["elementary_bits_per_second"] <= args.max_elementary_bps
    result["checks"] = checks
    print(json.dumps(result, indent=2, allow_nan=False))
    if not all(checks.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
