#!/usr/bin/env python3
"""Score a camera AV1 capture against independent Lanczos scaling.

Use --model-receipt to verify a HawkEye replay's exact source, PTS and decoded
hashes. Add --software-controls for matched-rate all-intra and low-delay libaom
controls. Supply --libaom-source and --libaom-build to compare single-slot LAST
with the default reference policy on the 135-frame Blackmagic fixture. Raw
frames and newly encoded controls are held only in temporary files.
"""

import argparse
from collections import Counter
from fractions import Fraction
import hashlib
import json
from math import ceil
from pathlib import Path
import re
from runpy import run_path
from shutil import which
from statistics import mean
import subprocess
from tempfile import TemporaryDirectory


FRAME_BYTES = 1920 * 1080 * 3 // 2
SCORER = Path(__file__).resolve().parents[4] / "tests" / "score_output_quality.py"
REFERENCE_ENCODER = Path(__file__).with_name("encode_camera_reference_control.c").resolve()
SCALE = ("scale=1920:1080:flags=lanczos+accurate_rnd:in_range=tv:out_range=tv:"
         "in_color_matrix=bt709:out_color_matrix=bt709,format=yuv420p")
DECODE = ("libdav1d", "libaom-av1")
SHOWINFO = re.compile(r"showinfo[^\n]*?\bn:\s*(\d+)\s+pts:\s*(-?\d+)"
                      r"[^\n]*?\bs:(\d+)x(\d+)[^\n]*?\biskey:(\d)\s+type:\s*([A-Z?])")
REFERENCE_FORMAT = ["-f", "rawvideo", "-video_size", "1920x1080", "-pixel_format", "yuv420p"]
RAW_OUTPUT = ["-map", "0:v:0", "-fps_mode", "passthrough", "-pix_fmt", "yuv420p",
              "-filter_threads", "1", "-threads", "1", "-f", "rawvideo"]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def decode_args(base, decoder, capture, filters):
    return [*base, "-threads", "1", "-err_detect", "explode", "-c:v", decoder,
            "-f", "obu", "-i", capture, "-vf", filters, *RAW_OUTPUT]


def picture_log(log):
    rows = SHOWINFO.findall(log)
    if not rows or [int(row[0]) for row in rows] != list(range(len(rows))):
        raise ValueError("decoded frame log is empty or not sequential")
    return rows


def raw_file(command, output):
    result = subprocess.run([*command, output], stderr=subprocess.PIPE, text=True)
    if result.returncode:
        raise ValueError(f"FFmpeg could not decode {output.name}\n{result.stderr[-2000:]}")
    return result.stderr


def streamed_digest(command, expected_bytes):
    with subprocess.Popen([*command, "pipe:1"], stdout=subprocess.PIPE) as process:
        observed = hashlib.sha256()
        count = 0
        while payload := process.stdout.read(1024 * 1024):
            observed.update(payload)
            count += len(payload)
        if process.wait() or count != expected_bytes:
            raise ValueError(f"independent decoder emitted {count} bytes, expected {expected_bytes}")
    return observed.hexdigest()


def compare(ffmpeg, capture, reference, decoded, count, fps, canonical):
    base = [ffmpeg, "-nostdin", "-hide_banner", "-xerror"]
    crop = "crop=1920:1080:0:0"
    command = decode_args([*base, "-v", "info"], DECODE[0], capture, "showinfo," + crop)
    rows = picture_log(raw_file(command, decoded))
    try:
        if (len(rows) != count or decoded.stat().st_size != count * FRAME_BYTES
                or any((row[2], row[3]) not in (("1920", "1080"), ("1920", "1088")) for row in rows)):
            raise ValueError(f"{capture} differs from the expected 1080p frame count or geometry")
        other = decode_args([*base, "-v", "error"], DECODE[1], capture, crop)
        independent = streamed_digest(other, count * FRAME_BYTES)
        score = canonical(str(ffmpeg), "1080p", fps, decoded, reference, capture.stat().st_size)
        if score["decoded_sha256"] != independent:
            raise ValueError(f"independent decoders disagree on {capture}")
    finally:
        decoded.unlink(missing_ok=True)
    scores = [row["vmaf"] for row in score["frame_metrics"]]
    window = min(len(scores), ceil(fps))
    worst, start = min((mean(scores[i:i + window]), i) for i in range(count - window + 1))
    return {"encoded_sha256": digest(capture),
            "decoded_i420_sha256": dict.fromkeys(DECODE, independent),
            "frames": count, "keyframe_indices": [int(row[0]) for row in rows if row[4] == "1"],
            "frames_by_decoder_type": dict(Counter(row[5] for row in rows)),
            "elementary_bytes": score["elementary_bytes"],
            "elementary_bits_per_second": score["elementary_bits_per_second"],
            "vmaf": score["vmaf"], "vmaf_model": score["vmaf_model"], "libvmaf_version": score["libvmaf_version"],
            "worst_approximate_one_second": {"start_frame": start, "frames": window,
                                             "duration_seconds": float(window / fps), "mean_vmaf": worst},
            "pooled_psnr_db_yuv": score["pooled_psnr_db_yuv"], "ssim": score["ssim"]}


def encode_control(base, reference, output, count, fps, gop, target):
    requested = round(target * 0.9)
    attempts = []
    for _ in range(5):
        command = [*base, "-v", "error", *REFERENCE_FORMAT, "-framerate", str(fps),
                   "-i", reference, "-frames:v", str(count), "-an", "-c:v", "libaom-av1",
                   "-usage", "realtime", "-cpu-used", "8", "-tiles", "2x1", "-g", str(gop),
                   "-keyint_min", str(gop), "-lag-in-frames", "0", "-threads", "1", "-row-mt", "0",
                   "-b:v", str(requested), "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709",
                   "-f", "obu", output]
        subprocess.run(command, check=True)
        actual = float(output.stat().st_size * 8 * fps / count)
        relative_error = actual / target - 1
        attempts.append({"requested_bits_per_second": requested, "actual_bits_per_second": actual})
        if abs(relative_error) <= 0.025:
            return {"target_bits_per_second": target, "gop": gop, "relative_rate_error": relative_error,
                    "attempts": attempts, "final_command": list(map(str, command))}
        output.unlink()
        requested = round(requested * target / actual)
    raise ValueError(f"libaom control bitrate did not converge within 2.5 percent: {attempts}")


def reference_headers(base, capture, frames, last_only):
    command = [*base, "-v", "info", "-f", "obu", "-i", capture, "-map", "0:v:0",
               "-c:v", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"]
    log = subprocess.run(command, check=True, stderr=subprocess.PIPE, text=True).stderr
    refs = [int(value) for value in re.findall(r"ref_frame_idx\[\d\].*?=\s*(\d+)\s*$", log, re.M)]
    refresh = [int(value) for value in re.findall(r"refresh_frame_flags.*?=\s*(\d+)\s*$", log, re.M)]
    types = [int(value) for value in re.findall(r"\bframe_type\s+\S+\s+=\s*(\d+)\s*$", log, re.M)]
    existing = [int(value) for value in re.findall(r"\bshow_existing_frame\s+\S+\s*=\s*(\d+)\s*$", log, re.M)]
    if types != [0] + [1] * (frames - 1) or any(existing):
        raise ValueError("reference control must contain one keyframe and only shown inter pictures after it")
    if last_only and (refs != [0] * (7 * (frames - 1)) or refresh != [1] * (frames - 1)):
        raise ValueError("LAST-only control did not reference and refresh slot 0 on every inter frame")
    return {"inter_reference_slots": sorted(set(refs)), "inter_reference_index_fields": len(refs),
            "inter_refresh_masks": sorted(set(refresh)), "inter_refresh_fields": len(refresh)}


def compare_reference_slots(args, base, reference, decoded, software, count, fps, canonical):
    if count != 135 or fps != Fraction(30000, 1001):
        raise ValueError("linked-libaom controls require the 135-picture 30000/1001 Blackmagic fixture")
    library = args.libaom_build.resolve() / "libaom.a"
    encoder = reference.with_name("encode_reference_control")
    subprocess.run([args.cc, "-std=c99", "-O2", "-I", args.libaom_source.resolve(),
                    REFERENCE_ENCODER, library, "-lm", "-pthread", "-o", encoder], check=True)
    controls = {}
    for policy, requested in (("last", args.last_request_kbps), ("default", args.default_request_kbps)):
        result = subprocess.check_output([encoder, reference, software, str(requested), policy], text=True)
        headers = reference_headers(base, software, count, policy == "last")
        measured = compare(base[0], software, reference, decoded, count, fps, canonical)
        if measured["keyframe_indices"] != [0]:
            raise ValueError(f"unexpected decoded GOP for {policy}")
        controls[policy] = {"requested_bits_per_second": requested * 1000,
                            "encoder_status": result.strip(), **headers, **measured}
        software.unlink()
    last_rate = controls["last"]["elementary_bits_per_second"]
    default_rate = controls["default"]["elementary_bits_per_second"]
    if abs(last_rate / args.target_bps - 1) > 0.05 or abs(default_rate / last_rate - 1) > 0.025:
        raise ValueError(f"reference tests missed the delivered target or match ({last_rate:.0f}, {default_rate:.0f} bps)")
    return {"scope": "same-library direct software encode with selected reference policy",
            "encoder_source_sha256": digest(REFERENCE_ENCODER), "libaom_archive_sha256": digest(library),
            "controls": controls}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=lambda value: Path(value).resolve())
    parser.add_argument("capture", type=lambda value: Path(value).resolve())
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--model-receipt", type=Path,
                        help="bind to a sealed replay receipt with source/capture SHA-256 and source timestamps")
    parser.add_argument("--software-controls", action="store_true")
    parser.add_argument("--target-bps", type=int, default=5_056_000)
    parser.add_argument("--libaom-source", type=Path, help="libaom 3.8.2 source tree")
    parser.add_argument("--libaom-build", type=Path, help="matching build with libaom.a")
    parser.add_argument("--last-request-kbps", type=int, default=3960)
    parser.add_argument("--default-request-kbps", type=int, default=5754)
    parser.add_argument("--cc", default="cc")
    args = parser.parse_args()
    if args.target_bps <= 0:
        parser.error("--target-bps must be positive")
    if bool(args.libaom_source) != bool(args.libaom_build):
        parser.error("--libaom-source and --libaom-build must be supplied together")
    if min(args.last_request_kbps, args.default_request_kbps) <= 0:
        parser.error("the linked-libaom bitrate requests must be positive")
    tool = which(args.ffmpeg)
    if tool is None:
        parser.error("FFmpeg built with libvmaf, libaom-av1 and libdav1d is required")
    ffmpeg = Path(tool).resolve()
    source_sha, capture_sha = digest(args.source), digest(args.capture)
    model = json.loads(args.model_receipt.read_text()) if args.model_receipt else None
    if model and (source_sha != model["source_clip_sha256"] or capture_sha != model["capture_sha256"]):
        raise ValueError("source or AV1 capture hash differs from the sealed replay")
    base = [ffmpeg, "-nostdin", "-hide_banner", "-xerror"]
    canonical = run_path(str(SCORER))["measure"]
    report = {"scope": "offline 1080p SDR scoring against stock-decode Lanczos reference",
              "source_sha256": source_sha, "ffmpeg_sha256": digest(ffmpeg),
              "ffmpeg_version": subprocess.check_output([ffmpeg, "-version"], text=True).splitlines()[0],
              "reference_filter": SCALE, "nearest_rank_frame_p05": True}
    with TemporaryDirectory(prefix="camera-e2e-") as work:
        reference, decoded, software = (Path(work) / name for name in ("ref.i420", "decoded.i420", "control.obu"))
        log = raw_file([*base, "-v", "info", "-threads", "1", "-i", args.source,
                        "-vf", "showinfo," + SCALE, *RAW_OUTPUT], reference)
        rows = picture_log(log)
        config = re.search(r"config in time_base: (\d+/\d+), frame_rate: (\d+/\d+)", log)
        if config is None:
            raise ValueError("source has no concrete FFmpeg time base and frame rate")
        time_base, fps = map(Fraction, config.groups())
        count = len(rows)
        pts = [int(row[1]) for row in rows]
        if fps <= 0 or any((pts[i] - pts[0]) * time_base * fps != i for i in range(count)):
            raise ValueError("source frames are not contiguous at the reported presentation cadence")
        if count * FRAME_BYTES != reference.stat().st_size:
            raise ValueError("independent reference does not contain the exact expected frame bytes")
        if model:
            if (str(time_base) != model["source_time_base"] or str(fps) != model["source_frame_rate"]
                    or pts != [row[0] for row in model["source_timestamps"]]):
                raise ValueError("source display timestamps differ from the sealed replay")
            report["replay_receipt_sha256"] = digest(args.model_receipt)
            report["capture_physical_hardware"] = model["physical_hardware"]
        report.update(frames=count, presentation_fps=str(fps), duration_seconds=float(count / fps),
                      source_time_base=str(time_base), first_pts=pts[0], last_pts=pts[-1],
                      reference_i420_sha256=digest(reference))
        capture = compare(ffmpeg, args.capture, reference, decoded, count, fps, canonical)
        if model and capture["decoded_i420_sha256"] != model["stock_decoder_i420_sha256"]:
            raise ValueError("stock decoded hashes differ from the sealed replay")
        report["capture"] = capture
        report["software_controls"] = {}
        if args.software_controls:
            candidate_rate = round(capture["elementary_bits_per_second"])
            for name, gop, target in (("low-delay-target", count, args.target_bps),
                                      ("all-intra-target", 1, args.target_bps),
                                      ("all-intra-capture-rate", 1, candidate_rate)):
                settings = encode_control(base, reference, software, count, fps, gop, target)
                control = compare(ffmpeg, software, reference, decoded, count, fps, canonical)
                if control["keyframe_indices"] != list(range(0, count, gop)):
                    raise ValueError(f"unexpected keyframe positions in {name}")
                report["software_controls"][name] = {**settings, **control}
                software.unlink()
        if args.libaom_source:
            report["software_reference_count_diagnostic"] = compare_reference_slots(
                args, base, reference, decoded, software, count, fps, canonical)
    args.receipt.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
