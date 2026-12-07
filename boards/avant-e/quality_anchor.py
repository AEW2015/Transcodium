#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Select verified 1080p30 holdout rasters and encode low-delay software anchors."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from quality import FORMAT, FPS, FRAME_BYTES, HEIGHT, WIDTH, digest, frame_count, run
from quality_camera_fixture import checked_planes


ENCODERS = {
    "av1": ("libaom-av1", "-cpu-used", "6", "-row-mt", "1", "-lag-in-frames", "0",
            "-auto-alt-ref", "0"),
    "avc": ("libx264", "-preset", "medium", "-tune", "zerolatency", "-bf", "0",
            "-sc_threshold", "0"),
    "hevc": ("libx265", "-preset", "medium", "-tune", "zerolatency", "-bf", "0",
             "-x265-params", "pools=2:frame-threads=1:log-level=error:scenecut=0:rc-lookahead=0"),
}


def select_reference(args):
    manifest = json.loads((args.fixture / "manifest.json").read_text())
    units = manifest["access_units"]
    raster = args.fixture / "scaled.nv12"
    if frame_count(raster) != len(units):
        raise ValueError("Fixture manifest and scaled reference disagree on frame count")
    if args.indices != sorted(set(args.indices)) or not (0 <= args.indices[0] <= args.indices[-1] < len(units)):
        raise ValueError("Frame indices must be unique, in order and inside the fixture")
    if any((next_index - index) * FPS != args.source_fps
           for index, next_index in zip(args.indices, args.indices[1:])):
        raise ValueError("Frame indices must select a uniform 30 fps sequence")

    with raster.open("rb") as source, TemporaryDirectory(prefix="avant-holdout-") as directory:
        pending = Path(directory) / "reference.yuv"
        with pending.open("wb") as output:
            for index in args.indices:
                source.seek(index * FRAME_BYTES)
                try:
                    y, u, v = checked_planes(source.read(FRAME_BYTES), units[index]["scaled"])
                except ValueError as error:
                    raise ValueError(f"{raster} frame {index}: {error}") from error
                output.write(y)
                output.write(u)
                output.write(v)
        with pending.open("rb") as source, args.output.open("xb") as output:
            shutil.copyfileobj(source, output)
    return {"fixture_input_sha256": manifest["input_sha256"], "source_url": args.source_url,
            "source_fps": args.source_fps, "indices": args.indices, "frames": len(args.indices),
            "output_fps": FPS, "reference_sha256": digest(args.output)}


def encode_anchor(args):
    frames = frame_count(args.reference)
    cbr = args.av1_cbr_buffer_ms is not None
    steps = 1 if args.codec == "av1" else 4
    if cbr:
        low, high = max(1, args.target_kbps // 4), args.target_kbps * 2
        point = args.target_kbps
    else:
        low, high = 0, 63 if args.codec == "av1" else 51 * steps
        point = (low + high) // 2
    encoder = ENCODERS[args.codec]
    if args.codec == "av1":
        encoder += ("-usage", "realtime") if cbr else ("-b:v", "0")
    if args.max_reference_frames is not None:
        encoder += ("-aom-params", f"max-reference-frames={args.max_reference_frames}")
    command = (args.ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-y",
               "-f", "rawvideo", "-pixel_format", "yuv420p", "-video_size", f"{WIDTH}x{HEIGHT}",
               "-framerate", str(FPS), "-i", str(args.reference), "-c:v", *encoder,
               "-threads", "2", "-g", str(args.gop), "-f", FORMAT[args.codec])
    best = None
    attempts = []
    with TemporaryDirectory(prefix="avant-anchor-") as directory:
        output = Path(directory) / "trial.bin"
        selected = Path(directory) / "selected.bin"
        while low <= high:
            if cbr:
                nominal = f"{point}k"
                options = ("-b:v", nominal, "-minrate", nominal, "-maxrate", nominal,
                           "-bufsize", str(point * args.av1_cbr_buffer_ms))
                trial = {"nominal_kbps": point}
            else:
                crf = format(point / steps, "g")
                options = ("-crf", crf)
                trial = {"crf": crf}
            run(*command, *options, str(output))
            bitrate = output.stat().st_size * 8 * FPS / frames / 1000
            trial["kbps"] = bitrate
            attempts.append(trial)
            if best is None or abs(bitrate - args.target_kbps) < abs(best["kbps"] - args.target_kbps):
                best = trial
                best_options = options
                shutil.copyfile(output, selected)
            if abs(bitrate - args.target_kbps) <= .02 * args.target_kbps:
                break
            increase = bitrate < args.target_kbps if cbr else bitrate > args.target_kbps
            if increase:
                low = point + 1
            else:
                high = point - 1
            point = (low + high) // 2
        with selected.open("rb") as source, args.output.open("xb") as output_file:
            shutil.copyfileobj(source, output_file)
    return {"reference_sha256": digest(args.reference), "anchor_sha256": digest(args.output),
            "codec": args.codec, "gop": args.gop, "max_reference_frames": args.max_reference_frames,
            "rate_control": "realtime_cbr" if cbr else "crf", "av1_cbr_buffer_ms": args.av1_cbr_buffer_ms,
            "frames": frames, "fps": FPS,
            "target_kbps": args.target_kbps, "selected": best, "attempts": attempts,
            "pass": abs(best["kbps"] - args.target_kbps) <= .05 * args.target_kbps,
            "ffmpeg_version": run(args.ffmpeg, "-version").splitlines()[0],
            "ffmpeg_args": [*command, *best_options, str(args.output)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    reference = modes.add_parser("reference", help="select and check planar frames from a scaled NV12 fixture")
    reference.add_argument("fixture", type=Path)
    reference.add_argument("output", type=Path)
    reference.add_argument("--indices", type=int, nargs="+", required=True)
    reference.add_argument("--source-fps", type=int, required=True)
    reference.add_argument("--source-url")
    anchor = modes.add_parser("anchor", help="search a low-delay encode against a declared rate")
    anchor.add_argument("reference", type=Path)
    anchor.add_argument("output", type=Path)
    anchor.add_argument("--codec", choices=ENCODERS, required=True)
    anchor.add_argument("--target-kbps", type=int, required=True)
    anchor.add_argument("--gop", type=int, default=1)
    anchor.add_argument("--max-reference-frames", type=int, choices=range(3, 8),
                        help="cap references per frame for a libaom AV1 inter GOP")
    anchor.add_argument("--av1-cbr-buffer-ms", type=int,
                        help="use libaom realtime CBR with the declared rate-buffer duration")
    anchor.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    if args.mode == "anchor" and (args.target_kbps < 1 or args.gop < 1):
        parser.error("Bitrate and GOP length must be positive")
    if args.mode == "anchor" and args.max_reference_frames is not None and (args.codec != "av1" or args.gop == 1):
        parser.error("--max-reference-frames requires an AV1 inter GOP")
    if args.mode == "anchor" and args.av1_cbr_buffer_ms is not None and (args.codec != "av1" or args.av1_cbr_buffer_ms < 1):
        parser.error("--av1-cbr-buffer-ms requires AV1 and a positive buffer duration")
    if args.mode == "reference" and args.source_fps < 1:
        parser.error("Source frame rate must be positive")
    try:
        report = select_reference(args) if args.mode == "reference" else encode_anchor(args)
    except subprocess.CalledProcessError as error:
        print(error.output.strip() or str(error), file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError) as error:
        print(str(error), file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0 if report.get("pass", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
