"""Compare the archived Agilex 5 AV1 capture with a matched-size libaom encode."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import time

from score_quality import psnr_summary, scale_i420, score, summary
from verify import check, verify_decode, verify_fixture


FPS = 30
SIZE = 1920 * 1080 * 3 // 2
TOLERANCE = 0.05
HERE = Path(__file__).resolve().parent


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def search(args, directory, reference, frames, target):
    history = []
    closest = (float("inf"), None, None)
    common = [args.ffmpeg, "-nostdin", "-v", "error", "-xerror", "-f", "rawvideo", "-pixel_format",
              "yuv420p", "-video_size", "1920x1080", "-framerate", str(FPS), "-i", str(reference),
              "-an", "-c:v", "libaom-av1", "-cpu-used", str(args.cpu_used), "-threads:v", "2",
              "-lag-in-frames", "0", "-g", "3", "-keyint_min", "3"]

    def encode(mode, setting, options, key_interval=3):
        nonlocal closest
        stream = directory / f"software-{mode}-{setting}.obu"
        start = time.perf_counter()
        subprocess.run([*common, *options, "-f", "obu", str(stream)], check=True, timeout=180)
        elapsed = time.perf_counter() - start
        size = stream.stat().st_size
        error = abs(size / target - 1)
        attempt = {"rate_control": mode, "setting": setting, "key_interval": key_interval, "bytes": size,
                   "relative_size_error": round(error, 6),
                   "encode_wall_seconds": round(elapsed, 6), "encode_fps": round(frames / elapsed, 4)}
        history.append(attempt)
        print(f"{mode} {setting}: {size:,} bytes for {target:,}-byte target", flush=True)
        if error < closest[0]:
            closest = error, attempt, stream
        return size

    for mode, controls, key_interval in (
            ("crf", [], 3), ("realtime_crf", ["-usage", "realtime"], 3),
            ("long_gop_crf", ["-g", str(frames), "-keyint_min", str(frames)], frames)):
        lo, hi = 0, 63
        while lo <= hi and closest[0] > TOLERANCE:
            crf = (lo + hi) // 2
            size = encode(mode, crf, [*controls, "-crf", str(crf), "-b:v", "0"], key_interval)
            if size > target:
                lo = crf + 1
            else:
                hi = crf - 1
    if closest[0] > TOLERANCE:
        pending = round(8 * target * FPS / frames / 1000) * 1000
        tried = set()
        for _ in range(8):
            if pending in tried:
                break
            tried.add(pending)
            rate = str(pending)
            size = encode("realtime_cbr_bps", pending, ["-usage", "realtime", "-b:v", rate, "-minrate", rate,
                          "-maxrate", rate, "-bufsize", str(pending // 2), "-qmin", "0", "-qmax", "63"])
            if closest[0] <= TOLERANCE:
                break
            pending = round(max(16000, pending * (target / size) ** 0.9) / 1000) * 1000
    error, chosen, stream = closest
    return {"status": "within_tolerance" if error <= TOLERANCE else "outside_tolerance",
            **chosen, "attempts": history, "bitstream_sha256": digest(stream)}, stream


def decode(args, stream, output, codec, frames):
    subprocess.run([args.ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads:v", "1", "-c:v", codec,
                    "-f", "obu", "-i", str(stream), "-an", "-fps_mode", "passthrough", "-pix_fmt", "yuv420p",
                    "-threads:v", "1", "-c:v", "rawvideo", "-f", "rawvideo", str(output)], check=True, timeout=120)
    check(output.stat().st_size, SIZE * frames, f"{codec} software output length")


def scores(ffmpeg, directory, frames):
    rows, vmaf_version = score(ffmpeg, directory)
    check(len(rows), frames, "matched quality frame count")
    return {"psnr_db": {plane: psnr_summary(rows, plane) for plane in ("y", "cb", "cr", "all")},
            "ssim": {plane: summary([row["ssim"][plane] for row in rows]) for plane in ("y", "cb", "cr", "all")},
            "vmaf": summary([row["vmaf"] for row in rows]), "per_frame": rows, "libvmaf_version": vmaf_version}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg with dav1d, libaom and libvmaf")
    parser.add_argument("--cpu-used", type=int, default=6, choices=range(0, 9))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    source, capture, manifest = verify_fixture()
    frames = len(manifest["frames"])
    with tempfile.TemporaryDirectory(prefix="agilex5-matched-av1-") as temp:
        board_dir, soft_dir = (Path(temp) / name for name in ("board", "software"))
        board_dir.mkdir()
        soft_dir.mkdir()
        board_ref, software_ref = (directory / "reference.i420" for directory in (board_dir, soft_dir))
        with board_ref.open("wb") as reference:
            verify_decode(args.ffmpeg, source, "hevc", manifest, lambda picture: scale_i420(picture, reference))
        software_ref.write_bytes(board_ref.read_bytes())
        with (board_dir / "capture.i420").open("wb") as output:
            verify_decode(args.ffmpeg, capture, "libdav1d", manifest, output.write)
        verify_decode(args.ffmpeg, capture, "libaom-av1", manifest)
        target = capture.stat().st_size
        software, stream = search(args, soft_dir, software_ref, frames, target)
        best, alternate = soft_dir / "capture.i420", soft_dir / "alternate.i420"
        decode(args, stream, best, "libdav1d", frames)
        decode(args, stream, alternate, "libaom-av1", frames)
        check(digest(best), digest(alternate), "software decoded hashes from dav1d and libaom")
        software.update(decoded_sha256=digest(best), bits_per_second=round(8 * software["bytes"] * FPS / frames, 3),
                        quality=scores(args.ffmpeg, soft_dir, frames))
        board = {"bytes": target, "bitstream_sha256": digest(capture),
                 "bits_per_second": round(8 * target * FPS / frames, 3),
                 "decoded_sha256": digest(board_dir / "capture.i420"),
                 "quality": scores(args.ffmpeg, board_dir, frames)}
        report = {"schema_version": 1, "fixture": "Agilex 5 15-picture HEVC/AV1 capture",
                  "frames": frames, "fps": FPS, "size": [1920, 1080], "rate_tolerance": TOLERANCE,
                  "reference_sha256": digest(board_ref), "source_hevc_sha256": digest(source),
                  "ffmpeg_version": subprocess.check_output([args.ffmpeg, "-version"], text=True).splitlines()[0],
                  "vmaf_model": "vmaf_v0.6.1", "software_options": {"encoder": "libaom-av1", "cpu_used": args.cpu_used,
                                      "threads": 2, "lag_in_frames": 0},
                  "independent_decoders": ["libdav1d", "libaom-av1"], "board": board, "software": software,
                  "runner_sha256": {name: hashlib.sha256((HERE / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                                    for name in ("compare_av1.py", "score_quality.py", "verify.py", "fixtures/manifest.json")}}
        if software["status"] == "within_tolerance":
            report["software_minus_board"] = {
                "vmaf_mean": round(software["quality"]["vmaf"]["mean"] - board["quality"]["vmaf"]["mean"], 6),
                "ssim_mean": round(software["quality"]["ssim"]["all"]["mean"] - board["quality"]["ssim"]["all"]["mean"], 6),
            }
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
