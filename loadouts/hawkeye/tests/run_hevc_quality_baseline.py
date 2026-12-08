#!/usr/bin/env python3
"""Reproduce the board-matched HEVC-to-AV1 quality baselines from pinned packets."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from score_output_quality import GEOMETRIES, measure


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "hevc-native-replay"))
from replay import COUNT, PROFILES, checked, digest, fixture_data, require


def decode(ffmpeg, codec, container, source, output):
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-f", container,
                    "-c:v", codec, "-i", str(source), "-fps_mode", "passthrough",
                    "-pix_fmt", "yuv420p", "-f", "rawvideo", str(output)], check=True)


def normalize(source, destination, geometry):
    import numpy as np

    with source.open("rb") as raw, destination.open("wb") as normalized:
        for _ in range(COUNT):
            for width, height in ((3840, 2160), (1920, 1080), (1920, 1080)):
                plane = np.frombuffer(raw.read(width * height), dtype=np.uint8).reshape(height, width)
                plane = plane.astype(np.uint16)
                if geometry == "1080p":
                    area = (plane[::2, ::2] + plane[::2, 1::2] + plane[1::2, ::2] + plane[1::2, 1::2] + 2) >> 2
                else:
                    horizontal = np.empty((height, width * 2 // 3), dtype=np.uint16)
                    horizontal[:, ::2] = 2 * plane[:, ::3] + plane[:, 1::3]
                    horizontal[:, 1::2] = plane[:, 1::3] + 2 * plane[:, 2::3]
                    area = np.empty((height * 2 // 3, width * 2 // 3), dtype=np.uint16)
                    area[::2, :] = (2 * horizontal[::3, :] + horizontal[1::3, :] + 4) // 9
                    area[1::2, :] = (horizontal[1::3, :] + 2 * horizontal[2::3, :] + 4) // 9
                normalized.write(area.astype(np.uint8).tobytes())
        require(not raw.read(1), "HEVC decoder produced extra pictures")


def compare_metrics(current, baseline):
    for name in ("geometry", "frames", "playback_fps", "pixel_format", "decoded_sha256",
                 "reference_sha256", "vmaf_model", "vmaf_geometry", "elementary_bytes"):
        require(current[name] == baseline[name], f"quality baseline {name} differs")
    for plane in "YUV":
        require(abs(current["pooled_psnr_db_yuv"][plane] - baseline["pooled_psnr_db_yuv"][plane]) <= 0.1,
                f"{plane} PSNR differs by more than 0.1 dB")
    for percentile in ("minimum", "p05", "mean"):
        require(abs(current["ssim"]["All"][percentile] - baseline["ssim"]["All"][percentile]) <= 0.001,
                f"SSIM {percentile} differs by more than 0.001")
        require(abs(current["vmaf"][percentile] - baseline["vmaf"][percentile]) <= 0.5,
                f"VMAF {percentile} differs by more than 0.5")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--geometry", choices=GEOMETRIES, default="1080p")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--capture", type=Path, help="compare a real or simulated AV1 capture to the frozen oracle")
    args = parser.parse_args()
    if args.geometry == "1440p" and args.capture is None:
        parser.error("1440p replay requires the physical 24-picture AV1 capture")
    ffmpeg = shutil.which(args.ffmpeg)
    if ffmpeg is None:
        parser.error("FFmpeg with libdav1d, libaom-av1 and libvmaf is required")
    ffmpeg = str(Path(ffmpeg).resolve())
    profile = PROFILES["uhd" if args.geometry == "uhd" else "1080p"]
    folder = "hevc-uhd-15hz" if args.geometry == "uhd" else "hevc-1080p-32hz"
    fixture = HERE / "paced-pio" / folder / "fixture"
    baseline_file = HERE.parents[2] / "benchmarks/hawkeye/physical-output-quality-diagnostics.json"
    baseline, = [item for item in json.loads(baseline_file.read_text())["measurements"]
                 if item["profile"] == "HEVC to AV1 eight-GOP fixture"
                 and item["geometry"] == list(GEOMETRIES[args.geometry])]
    try:
        manifest, _, oracle = fixture_data(fixture, profile)
        with TemporaryDirectory(prefix="hawkeye-hevc-quality-") as work:
            work = Path(work)
            source = work / "input.hevc"
            source.write_bytes(b"".join(checked(fixture / profile.input_name.format(i), row["input_sha256"])
                                       .read_bytes() for i, row in enumerate(manifest["frames"])))
            capture = args.capture.resolve() if args.capture else work / "oracle.obu"
            if args.capture is None:
                capture.write_bytes(oracle)
            elif args.geometry == "1440p":
                receipt = json.loads((baseline_file.parent / baseline["physical_capture_receipt"]).read_text())
                board, = [run for run in receipt["runs"] if run["output_size"] == baseline["geometry"]]
                checked(capture, board["capture_sha256"])
            else:
                checked(capture, manifest["capture_sha256"])
            decoded, reference = work / "decoded.i420", work / "reference-uhd.i420"
            decode(ffmpeg, "hevc", "hevc", source, reference)
            if args.geometry != "uhd":
                scaled = work / "reference-normalized.i420"
                normalize(reference, scaled, args.geometry)
                reference = scaled
            decode(ffmpeg, "libdav1d", "obu", capture, decoded)
            other_decoder = subprocess.check_output(
                [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-f", "obu", "-c:v", "libaom-av1",
                 "-i", str(capture), "-pix_fmt", "yuv420p", "-c:v", "rawvideo", "-f", "hash", "-"], text=True)
            require(other_decoder.strip() == "SHA256=" + baseline["decoded_sha256"], "libaom reconstruction differs")
            result = measure(ffmpeg, args.geometry, Fraction(baseline["playback_fps"]),
                             decoded, reference, capture.stat().st_size)
            compare_metrics(result, baseline)
            result.update(input_sha256=digest(source), capture_sha256=digest(capture), baseline_sha256=digest(baseline_file),
                          verified_independent_decoders=["libdav1d", "libaom-av1"], baseline_pass=True)
    except (OSError, ImportError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"HEVC quality baseline failed: {error}\n")
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
