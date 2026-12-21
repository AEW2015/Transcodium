#!/usr/bin/env python3
"""Score fenced stripe packets against the NV12 input without writing raw decodes."""

import argparse
from fractions import Fraction
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from runpy import run_path
from statistics import mean
import subprocess

from run_stripe_quality import FRAME_BYTES, HAWKEYE, digest, fault_evidence


def decoded_digest(ffmpeg, codec, encoded, expected_bytes):
    command = [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-threads", "1",
               "-f", "obu", "-c:v", codec, "-i", encoded, "-f", "rawvideo", "-pix_fmt", "yuv420p",
               "-threads", "1", "pipe:1"]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        result = sha256()
        size = 0
        while data := process.stdout.read(1024 * 1024):
            result.update(data)
            size += len(data)
        if process.wait() or size != expected_bytes:
            raise ValueError(f"{codec} did not decode the expected number of complete pictures")
    return result.hexdigest()


def score(ffmpeg, encoded, scaler, work, count, fps, *, container="obu", decoder="libdav1d"):
    canonical = run_path(str(HAWKEYE / "tests/score_output_quality.py"))
    distribution, frame_stats = canonical["distribution"], canonical["frame_stats"]
    timebase = f"settb={fps.denominator}/{fps.numerator},setpts=N"
    graph = (f"[0:v]{timebase},split=3[a][b][c];[1:v]format=yuv420p,{timebase},split=3[d][e][f];"
             "[a][d]psnr=stats_file=psnr.log:shortest=1:repeatlast=0[p];"
             "[b][e]ssim=stats_file=ssim.log:shortest=1:repeatlast=0[s];"
             "[c][f]libvmaf=log_fmt=json:log_path=vmaf.json:model=version=vmaf_v0.6.1:"
             "n_threads=1:shortest=1:repeatlast=0[v]")
    command = [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-filter_complex_threads", "1",
               "-threads", "1", "-f", container, "-c:v", decoder, "-i", encoded,
               "-f", "rawvideo", "-video_size", "1920x1080", "-framerate", str(fps), "-pixel_format", "nv12", "-i", scaler,
               "-filter_complex", graph, "-map", "[p]", "-map", "[s]", "-map", "[v]",
               "-enc_time_base", "filter", "-fps_mode", "passthrough", "-frames:v", str(count), "-f", "null", "-"]
    subprocess.run(command, cwd=work, check=True)
    raw_vmaf = json.loads((work / "vmaf.json").read_text())
    if [frame["frameNum"] for frame in raw_vmaf["frames"]] != list(range(count)):
        raise ValueError("VMAF did not account for every aligned frame")
    vmaf = [frame["metrics"]["vmaf"] for frame in raw_vmaf["frames"]]
    psnr = frame_stats(work / "psnr.log", count)
    ssim = frame_stats(work / "ssim.log", count)
    frames = []
    pooled = {}
    for plane in "yuv":
        mse = mean(10 ** (-float(row[f"psnr_{plane}"]) / 10) for row in psnr)
        pooled[plane.upper()] = -10 * math.log10(mse) if mse else "inf"
    for i, value in enumerate(vmaf):
        frames.append({"frame": i, "vmaf": value,
                       "psnr_db": {plane.upper(): "inf" if psnr[i][f"psnr_{plane}"] == "inf"
                                   else float(psnr[i][f"psnr_{plane}"]) for plane in "yuv"},
                       "ssim": {plane: float(ssim[i][plane]) for plane in ("Y", "U", "V", "All")}})
    return {"vmaf_model": "vmaf_v0.6.1", "libvmaf_version": raw_vmaf["version"],
            "p05_method": "nearest rank on ascending frame scores, using 1-based ranks",
            "vmaf": distribution(vmaf), "pooled_psnr_db_yuv": pooled,
            "ssim": {plane: distribution([frame["ssim"][plane] for frame in frames]) for plane in ("Y", "U", "V", "All")},
            "frame_quality": frames}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("nv12", "capture", "profile_receipt", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--frames", type=int, default=300)
    parser.add_argument("--ffmpeg", type=lambda value: Path(value).absolute(), required=True)
    args = parser.parse_args()
    if args.frames < 1:
        parser.error("expected a positive frame count")
    profile = json.loads(args.profile_receipt.read_text())
    if args.nv12.stat().st_size < args.frames * FRAME_BYTES or digest(args.nv12) != profile["source_sha256"]:
        raise ValueError("the NV12 scaler capture differs from the input of the probe used to build the model")
    fps = Fraction(profile["fps"])
    encoded, log = (args.capture / name for name in ("camera.av1.obu", "packets.log"))
    lines = log.read_text().splitlines()
    rows = [tuple(map(int, line.split())) for line in lines if re.fullmatch(r"\d+(?: \d+)*", line)]
    size = encoded.stat().st_size
    if [row[0] for row in rows] != list(range(len(rows))) or sum(row[1] for row in rows) != size:
        raise ValueError("the fenced trace does not account for every captured byte")
    result = {key: profile[key] for key in ("source_sha256", "qindex", "gop", "packet_capacity_bytes",
                                           "tile_scratch_capacity_bytes", "stripe_receipt_sha256",
                                           "capture_driver_sha256", "staged_source_sha256", "fps")}
    result.update(scope="1080p AV1 stripe RTL replay through modeled DDR reads and packet retirement",
                  physical_hardware=False, requested_frames=args.frames, retired_frames=len(rows),
                  duration_seconds=float(len(rows) / fps), ffmpeg_sha256=digest(args.ffmpeg))
    args.output.mkdir(mode=0o700)
    if any(line.startswith("AV1_RTL_FAULT ") for line in lines):
        result["fault"] = fault_evidence(log, args.nv12, size, profile["tile_scratch_capacity_bytes"],
                                         profile["qindex"], profile["packet_capacity_bytes"])
    elif len(rows) == args.frames:
        hashes = {codec: decoded_digest(args.ffmpeg, codec, encoded, args.frames * FRAME_BYTES)
                  for codec in ("libdav1d", "libaom-av1")}
        if len(set(hashes.values())) != 1:
            raise ValueError("the two software AV1 decoders disagree")
        result.update(score(args.ffmpeg, encoded, args.nv12, args.output, args.frames, fps),
                      stock_decoded_i420_sha256=hashes)
        result["passes_vmaf_floors"] = result["vmaf"]["mean"] >= 90 and result["vmaf"]["p05"] >= 85
    else:
        raise ValueError(f"incomplete replay with {len(rows)} frames and no reported RTL fault")
    if rows:
        cycles = [row[3] for row in rows]
        result.update(maximum_packet_bytes=max(row[1] for row in rows), minimum_packet_bytes=min(row[1] for row in rows),
                      maximum_model_cycles=max(cycles), modeled_worst_fps_at_125_mhz=125e6 / max(cycles),
                      modeled_sequential_fps_at_125_mhz=125e6 / mean(cycles), encoded_sha256=digest(encoded),
                      max_ddr_startup_cycles=max(row[18] for row in rows), max_later_stripe_fill_wait_cycles=max(row[19] for row in rows),
                      achieved_elementary_bits_per_second=float(size * 8 * fps / len(rows)),
                      packets=[{"frame": row[0], "bytes": row[1], "stripe_release_cycles": row[3]} for row in rows])
    (args.output / "result.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    if "fault" in result:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
