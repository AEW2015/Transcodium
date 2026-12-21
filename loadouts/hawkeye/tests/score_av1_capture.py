#!/usr/bin/env python3
"""Check a 1080p AV1 encoder capture against its FPGA scaler output."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from score_output_quality import GEOMETRIES, measure, sha256


def score(capture, reference, fps, ffmpeg, ffprobe):
    fmt = ["-f", "obu"]
    probe = json.loads(subprocess.check_output([
        ffprobe, "-v", "error", *fmt, "-select_streams", "v:0",
        "-show_packets", "-show_frames", "-show_entries",
        "stream=width,height,pix_fmt:packet=size:frame=key_frame", "-of", "json", capture,
    ]))
    width, height = GEOMETRIES["1080p"]
    if probe.get("streams") != [{"width": width, "height": height, "pix_fmt": "yuv420p"}]:
        raise ValueError("expected one 1920×1080 8-bit 4:2:0 stream")
    packet_bytes = [int(entry["size"]) for entry in probe.get("packets_and_frames", []) if entry["type"] == "packet"]
    if not packet_bytes or min(packet_bytes) <= 0:
        raise ValueError("capture contains no complete video packets")
    keys = [int(entry["key_frame"]) for entry in probe["packets_and_frames"] if entry["type"] == "frame"]

    with TemporaryDirectory(prefix="hawkeye-av1-score-") as directory:
        work = Path(directory)
        decoded = []
        for decoder in ("libdav1d", "libaom-av1"):
            path = work / f"{decoder}.i420"
            subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads", "2", *fmt,
                            "-c:v", decoder, "-i", capture, "-map", "0:v:0", "-fps_mode", "passthrough", "-f", "rawvideo",
                            "-pix_fmt", "yuv420p", path], check=True)
            decoded.append(path)
        result = measure(ffmpeg, "1080p", fps, decoded[0], reference, capture.stat().st_size)
        result["independent_decoded_sha256"] = sha256(decoded[1])

    result["capture_sha256"] = sha256(capture)
    result["maximum_elementary_packet_bytes"] = max(packet_bytes)
    if len(keys) != result["frames"] or keys[0] != 1:
        raise ValueError("expected a keyframe at the start of the matched capture")
    boundaries = [index for index, key in enumerate(keys) if key] + [len(keys)]
    result["maximum_gop_frames"] = max(end - start for start, end in zip(boundaries, boundaries[1:]))
    result["checks"] = {"identical_independent_decodes": result["decoded_sha256"] == result["independent_decoded_sha256"]}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="raw AV1 OBU capture in presentation order")
    parser.add_argument("reference", type=Path, help="I420 from the matching FPGA scaler surface")
    parser.add_argument("--fps", type=Fraction, default=Fraction(30000, 1001))
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    parser.add_argument("--qualify", action="store_true", help="enforce the per-clip production quality and duration checks")
    parser.add_argument("--max-elementary-bps", type=int)
    parser.add_argument("--max-packet-bytes", type=int)
    parser.add_argument("--max-gop-frames", type=int)
    args = parser.parse_args()
    limits = (args.max_elementary_bps, args.max_packet_bytes, args.max_gop_frames)
    if args.fps <= 0 or any(limit is not None and limit <= 0 for limit in limits):
        parser.error("cadence and declared limits must be positive")
    if args.qualify and any(limit is None for limit in limits):
        parser.error("qualification requires declared bitrate, packet-size and GOP limits")
    ffmpeg = shutil.which(args.ffmpeg)
    ffprobe = shutil.which(args.ffprobe)
    if not ffmpeg or not ffprobe:
        parser.error("FFmpeg with libvmaf, dav1d and libaom, and FFprobe are required")
    try:
        result = score(args.capture.resolve(), args.reference.resolve(), args.fps, ffmpeg, ffprobe)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"AV1 quality measurement failed: {error}\n")
    duration = Fraction(result["frames"]) / args.fps
    result["presentation_duration_seconds"] = str(duration)
    checks = result["checks"]
    if args.qualify:
        checks.update(minimum_duration=duration >= 10, mean_vmaf=result["vmaf"]["mean"] >= 90,
                      p05_vmaf=result["vmaf"]["p05"] >= 85)
    if args.max_elementary_bps is not None:
        checks["elementary_bitrate"] = result["elementary_bits_per_second"] <= args.max_elementary_bps
    if args.max_packet_bytes is not None:
        checks["packet_size"] = result["maximum_elementary_packet_bytes"] <= args.max_packet_bytes
    if args.max_gop_frames is not None:
        checks["gop"] = result["maximum_gop_frames"] <= args.max_gop_frames
    result["scope"] = "AV1 capture quality and packet budget" if args.qualify else "AV1 capture quality diagnostic"
    print(json.dumps(result, indent=2, allow_nan=False))
    if not all(checks.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
