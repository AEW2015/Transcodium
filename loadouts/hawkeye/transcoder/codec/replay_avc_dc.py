#!/usr/bin/env python3
"""Verify the fixed-QP AVC RTL, independent reconstruction and matched x264 anchor."""

import argparse
import json
from math import log10
import os
from pathlib import Path
import re
import subprocess

import numpy as np

from avc_dc_reference import FRAME_BYTES, HEIGHT, MAX_ERROR, WIDTH, generate as oracle
from generate_avc_headers import generate
from replay_prores import digest, save_json


RATE = 30


def reconstruction_psnr(source, decoded):
    sizes = [WIDTH * HEIGHT, WIDTH * HEIGHT // 4, WIDTH * HEIGHT // 4]
    pictures = source.stat().st_size // FRAME_BYTES
    if decoded.stat().st_size != source.stat().st_size:
        raise ValueError("Independent decoder changed visible picture count or dimensions")
    sse = [0, 0, 0]
    maximum_error = 0
    with source.open("rb") as orig, decoded.open("rb") as result:
        for _ in range(pictures):
            for plane, size in enumerate(sizes):
                delta = (np.frombuffer(orig.read(size), dtype=np.uint8).astype(np.int32)
                         - np.frombuffer(result.read(size), dtype=np.uint8))
                maximum_error = max(maximum_error, int(np.abs(delta).max()))
                sse[plane] += int(np.sum(delta * delta, dtype=np.int64))
    return {"psnr_db_yuv": [10 * log10(255**2 * count * pictures / error) if error else None
                            for count, error in zip(sizes, sse, strict=True)],
            "squared_error_yuv": sse, "maximum_absolute_sample_error": maximum_error}


def rate_file(path, pictures):
    return {"elementary_sha256": digest(path), "bytes": path.stat().st_size,
            "bitrate_bits_per_second": path.stat().st_size * 8 * RATE / pictures}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("input", type=Path, help="Visible 1920x1080 8-bit planar I420")
    parser.add_argument("--verilator", type=Path, required=True)
    parser.add_argument("--ffmpeg", type=Path, required=True)
    parse = parser.parse_args()
    out, source, verilator, ffmpeg = (item.resolve() for item in (parse.out, parse.input, parse.verilator, parse.ffmpeg))
    if not source.stat().st_size or source.stat().st_size % FRAME_BYTES:
        parser.error("The input must contain whole 1080p planar I420 pictures")
    pictures = source.stat().st_size // FRAME_BYTES
    out.mkdir(parents=True)
    here = Path(__file__).resolve().parent
    rom = out / "avc_intra_dc_headers.svh"
    generate(rom, pcm_first=False)
    harness = out / "avc_intra_dc_tb.cpp"
    harness.write_text((here / "avc_intra_pcm_tb.cpp").read_text().replace("Vavc_intra_pcm1080", "Vavc_intra_dc1080"))
    model = out / "obj"
    env = dict(os.environ)
    share = verilator.parents[1] / "share/verilator"
    if share.is_dir():
        env.setdefault("VERILATOR_ROOT", str(share))
        env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    build = [verilator, "--assert", "--cc", "--exe", "--build", "-j", "1", "--Mdir", model,
             "--top-module", "avc_intra_dc1080", f"-I{out}", here / "avc_intra_dc1080.sv", harness]
    with (out / "build.log").open("wb") as log:
        subprocess.run(build, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    expected = oracle(source, out)
    capture = out / "capture.h264"
    run = [model / "Vavc_intra_dc1080", source, capture]
    trace = out / "trace.tsv"
    with trace.open("wb") as log:
        subprocess.run(run, stdout=log, check=True, timeout=600)
    stats = [tuple(map(int, line.split())) for line in trace.read_text().splitlines()]
    for i, ((sequence, coded_bytes, cycles), entry) in enumerate(zip(stats, expected, strict=True)):
        if sequence != i or coded_bytes != entry["bytes"]:
            raise ValueError(f"RTL picture {i} bitstream length or sequence differs from the oracle")
        entry["rtl_cycles"] = cycles
    if digest(capture) != digest(out / "oracle.h264"):
        raise ValueError("RTL elementary stream differs from independent CAVLC and predictor oracle")

    commands = [build, run]
    common = [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror"]
    decoders = {}
    for name, stream in (("rtl", capture), ("x264", out / "x264-qp24.h264")):
        if name == "x264":
            encode = [*common, "-f", "rawvideo", "-pixel_format", "yuv420p", "-video_size", f"{WIDTH}x{HEIGHT}",
                      "-framerate", RATE, "-i", source, "-c:v", "libx264", "-profile:v", "baseline", "-preset", "fast",
                      "-threads:v", 1, "-qp", 24, "-x264-params", "cabac=0:ref=1:keyint=1:min-keyint=1:bframes=0:"
                      "ipratio=1:aq-mode=0:open-gop=0:scenecut=0:aud=1:repeat-headers=1", "-f", "h264", stream]
            commands.append(encode)
            subprocess.run(list(map(str, encode)), check=True)
        decoded = out / f"{name}-decoded.i420"
        decode = [*common, "-threads", "1", "-c:v", "h264", "-i", stream, "-map", "0:v:0",
                  "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-f", "rawvideo", decoded]
        commands.append(decode)
        subprocess.run(decode, check=True)
        decoders[name] = {**rate_file(stream, pictures), **reconstruction_psnr(source, decoded),
                          "decoded_sha256": digest(decoded)}
    if decoders["rtl"]["decoded_sha256"] != digest(out / "oracle.i420"):
        raise ValueError("The independent stock decoder did not match the encoder reconstruction")
    if decoders["rtl"]["maximum_absolute_sample_error"] > MAX_ERROR:
        raise ValueError("Output exceeded the configured maximum absolute sample error")

    inspect = [ffmpeg, "-nostdin", "-hide_banner", "-v", "info", "-xerror", "-i", capture, "-map", "0:v:0",
               "-c", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"]
    header_log = out / "headers.log"
    with header_log.open("wb") as log:
        subprocess.run(inspect, stderr=log, check=True)
    headers = header_log.read_text()
    fields = {}
    for field, value in (("profile_idc", 66), ("level_idc", 62), ("entropy_coding_mode_flag", 0),
                         ("pic_init_qp_minus26", -2), ("slice_qp_delta", 0)):
        observed = {int(value) for value in re.findall(rf"\b{field}\s+\d+\s+=\s+(-?\d+)", headers)}
        if observed != {value}:
            raise ValueError(f"Unexpected AVC {field}: {observed}")
        fields[field] = value
    if any(marker not in headers for marker in ("Constrained Baseline", "1920x1080", "Sequence Parameter Set",
                                                "Picture Parameter Set")):
        raise ValueError("The stock decoder did not confirm the AVC profile, dimensions or parameter sets")
    commands.append(inspect)

    muxed = out / "capture.mp4"
    mux = [*common, "-r", str(RATE), "-i", capture, "-map", "0:v:0", "-c", "copy",
           "-video_track_timescale", "30000", muxed]
    scan = [*common, "-copyts", "-i", muxed, "-map", "0:v:0", "-c", "copy", "-f", "framehash", "-"]
    subprocess.run(mux, check=True)
    form = subprocess.check_output(scan, text=True)
    expected_times = [[i * 1000, i * 1000, 1000] for i in range(pictures)]
    seen = [list(map(int, line.split(",")[1:4])) for line in form.splitlines() if line and line[0] != "#"]
    if "#tb 0: 1/30000" not in form or seen != expected_times:
        raise ValueError("Muxed fixed-QP AVC lost timestamps or picture order")
    commands += [mux, scan]
    save_json(out / "result.json", {"scope": "Fixed QP 24, progressive 1080p30 Constrained Baseline all-IDR",
                                    "source_sha256": digest(source), "maximum_configured_absolute_error": MAX_ERROR,
                                    "matched_outputs": decoders, "avc_header_fields": fields,
                                    "frames": expected, "muxed_sha256": digest(muxed),
                                    "mux_time_base": "1/30000", "mux_dts_pts_duration": seen,
                                    "commands": [list(map(str, command)) for command in commands]})


if __name__ == "__main__":
    main()
