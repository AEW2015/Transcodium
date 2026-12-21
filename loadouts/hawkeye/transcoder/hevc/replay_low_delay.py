#!/usr/bin/env python3
"""Replay Main HEVC one-reference IDR/P RTL and compare independently decoded output."""

import argparse
import json
import os
from pathlib import Path
import re
import runpy
import subprocess

from hevc_low_delay_model import idr_picture, ordered_samples, predicted_picture
from replay_pcm import (DEC265, DONOR, FFMPEG, FRAME_BYTES, HEIGHT, HERE, PICTURES, RATE,
                        WIDTH, X265, digest, locate, make_header, make_prefixes)


def directed(source, out):
    with source.open("rb") as stream:
        first, second = (stream.read(FRAME_BYTES) for _ in range(2))
    sparse = bytearray(first)
    sparse[1920 * 43 + 47:1920 * 43 + 53] = b"\x00\x00\x01\x00\x00\x03"
    sparse[-1] ^= 64
    with out.open("wb") as stream:
        stream.writelines((first, first, sparse, second, sparse, second, second))
    return "NNNFNNI"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Six normalized I420 pictures")
    parser.add_argument("out", type=Path)
    parser.add_argument("--verilator", type=Path, required=True)
    parser.add_argument("--directed", action="store_true")
    args = parser.parse_args()
    original, out, verilator = (item.resolve() for item in (args.source, args.out, args.verilator))
    if original.stat().st_size != PICTURES * FRAME_BYTES:
        parser.error("source must contain exactly six visible I420 pictures")
    out.mkdir(parents=True)
    source, schedule = original, "N" * PICTURES
    if args.directed:
        source = out / "directed.i420"
        schedule = directed(original, source)

    commands = {}

    def run(name, argv, env=None):
        commands[name] = argv = list(map(str, argv))
        with (out / f"{name}.log").open("wb") as log:
            subprocess.run(argv, cwd=out, env=env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=600)

    ff = [FFMPEG, "-nostdin", "-v", "error", "-xerror"]
    raw = ["-f", "rawvideo", "-framerate", RATE, "-video_size", f"{WIDTH}x{HEIGHT}", "-pixel_format", "yuv420p"]
    color = ["-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
             "-chroma_sample_location", "left"]
    options = X265 + ":ref=1:open-gop=0:weightp=0:max-merge=1:scenecut=0"
    template = out / "template.hevc"
    run("template", ff + raw + ["-i", source, "-frames:v", 1, "-c:v", "libx265", "-profile:v", "main", *color,
                                "-x265-params", options + ":keyint=15:min-keyint=15", "-f", "hevc", template])
    trace = [FFMPEG, "-nostdin", "-v", "info", "-xerror"]
    run("template-headers", trace + ["-i", template, "-c", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"])
    syntax = (out / "template-headers.log").read_text()
    fields = {name: {value for _, value in locate(syntax, name)} for name in (
        "log2_max_pic_order_cnt_lsb_minus4", "num_short_term_ref_pic_sets", "sps_temporal_mvp_enabled_flag",
        "num_ref_idx_l0_default_active_minus1", "weighted_pred_flag", "cabac_init_present_flag", "init_qp_minus26",
        "long_term_ref_pics_present_flag", "pps_deblocking_filter_disabled_flag",
    )}
    if list(fields.values()) != [{4}, {0}, {1}, {0}, {0}, {0}, {0}, {0}, {1}]:
        raise ValueError(f"The HEVC header template changed the fixed P syntax: {fields}")
    header = make_header(template.read_bytes(), syntax)
    prefixes = make_prefixes()
    (out / "header.hex").write_text("".join(f"{byte:02x}\n" for byte in header))
    (out / "prefixes.hex").write_text("".join(prefix.hex() + "\n" for prefix in prefixes))

    samples, oracle, visible = (out / name for name in ("samples.raw", "oracle.hevc", "expected.i420"))
    frames, reference, poc = [], None, 0
    with source.open("rb") as pictures, samples.open("wb") as ordered, oracle.open("wb") as encoded, \
            visible.open("wb") as published:
        for action in schedule:
            frame = pictures.read(FRAME_BYTES)
            current = ordered_samples(frame)
            intra = reference is None or action == "I"
            if intra:
                payload, skipped = idr_picture(header, current, prefixes), 0
            else:
                payload, skipped = predicted_picture(current, reference, poc)
            ordered.write(current)
            frames.append({"action": action, "published": action != "F", "slice": "IDR" if intra else "P",
                           "poc": 0 if intra else poc, "bytes": len(payload), "skipped_ctus": skipped,
                           "pcm_ctus": len(current) - skipped})
            if action == "F":
                reference = None
            else:
                published.write(frame)
                encoded.write(payload)
                reference = current
                poc = 1 if intra else poc + 1
    published = [f for f in frames if f["published"]]

    env = dict(os.environ)
    share = verilator.parents[1] / "share/verilator"
    if share.is_dir():
        env.setdefault("VERILATOR_ROOT", str(share))
        env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    obj = out / "obj"
    run("build", [verilator, "--assert", "--cc", "--exe", "--build", "-j", 2, "--top-module", "hevc_low_delay_encoder",
                  f"-GHEADER_BYTES={len(header)}", f"-I{DONOR / 'rtl/hevc'}", "-CFLAGS", "-DHEVC_LOW_DELAY", "--Mdir", obj,
                  HERE / "hevc_low_delay_encoder.sv", HERE / "hevc_cabac_writer.sv", HERE / "hevc_pcm_encoder.sv",
                  HERE / "hevc_pcm_tb.cpp"], env)
    stream, muxed = out / "capture.hevc", out / "capture.mp4"
    run("rtl", [obj / "Vhevc_low_delay_encoder", samples, stream, schedule])
    if digest(stream.read_bytes()) != digest(oracle.read_bytes()):
        raise ValueError("RTL HEVC IDR/P stream differed from the CABAC and slice oracle")
    cycles = re.findall(r"frame=(\d+) bytes=(\d+) stalled_cycles=(\d+)", (out / "rtl.log").read_text())
    for index, (row, stats) in enumerate(zip(cycles, frames, strict=True)):
        sequence, size, elapsed = map(int, row)
        if (sequence, size) != (index, stats["bytes"]):
            raise ValueError("RTL byte count differed from the low-delay oracle")
        stats["cycles"] = elapsed

    run("headers", trace + ["-i", stream, "-c", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"])
    headers = (out / "headers.log").read_text()
    observed_types = [value for _, value in locate(headers, "slice_type")]
    observed_pocs = [value for _, value in locate(headers, "slice_pic_order_cnt_lsb")]
    predicted = [f for f in published if f["slice"] == "P"]
    if (observed_types != [2 if f["slice"] == "IDR" else 1 for f in published] or
            observed_pocs != [f["poc"] for f in predicted] or
            [value for _, value in locate(headers, "num_negative_pics")] != [1] * len(predicted) or
            [value for _, value in locate(headers, "num_positive_pics")] != [0] * len(predicted) or
            [value for _, value in locate(headers, "five_minus_max_num_merge_cand")] != [4] * len(predicted) or
            [value for _, value in locate(headers, "slice_qp_delta")] != [-2] * len(published)):
        raise ValueError("HEVC profile syntax or reference progression differed from the expected schedule")
    run("mux", ff + ["-r", RATE, "-i", stream, "-c", "copy", "-video_track_timescale", 30000, muxed])
    run("mux-time", ff + ["-copyts", "-i", muxed, "-map", "0:v:0", "-c", "copy", "-f", "framehash", "-"])
    form = (out / "mux-time.log").read_text()
    times = [list(map(int, line.split(",")[1:4])) for line in form.splitlines() if line and line[0] != "#"]
    if "#tb 0: 1/30000" not in form or times != [[i * 1000, i * 1000, 1000] for i in range(len(published))]:
        raise ValueError("HEVC mux changed presentation or decoding order")

    outputs = {name: out / f"decoded-{name}.i420" for name in ("ffmpeg", "libde265")}
    run("decode-ffmpeg", ff + ["-i", muxed, "-pix_fmt", "yuv420p", "-f", "rawvideo", outputs["ffmpeg"]])
    run("decode-libde265", [DEC265, "-q", "-t", 0, "-o", outputs["libde265"], stream])
    decoded = {name: digest(path.read_bytes()) for name, path in outputs.items()}
    if any(value != digest(visible.read_bytes()) for value in decoded.values()):
        raise ValueError("Independent HEVC decoder mismatched the committed input and reconstruction")

    idr_indices = [i for i, f in enumerate(published) if f["slice"] == "IDR"]
    forced = ",".join(f"{i / RATE:.9f}" for i in idr_indices)
    anchor, anchor_decoded = out / "x265-qp24.hevc", out / "x265-decoded.i420"
    run("x265", ff + raw + ["-i", visible, "-c:v", "libx265", "-profile:v", "main", *color,
                             "-force_key_frames", forced, "-forced-idr", 1, "-x265-params", options + ":keyint=250:min-keyint=1",
                             "-f", "hevc", anchor])
    run("decode-anchor", trace + ["-i", anchor, "-vf", "showinfo", "-pix_fmt", "yuv420p", "-f", "rawvideo", anchor_decoded])
    anchor_types = re.findall(r"\btype:([IPB])\b", (out / "decode-anchor.log").read_text())
    if anchor_types != ["I" if f["slice"] == "IDR" else "P" for f in published]:
        raise ValueError("x265 anchor used a different picture-type schedule")
    score = runpy.run_path(str(HERE.parent / "reference/software_references.py"))["score"]
    result = {"scope": "HEVC Main QP24 IDR/P, reconstruct all PCM and zero-motion skip CTUs",
              "source_sha256": digest(original.read_bytes()), "replay_input_sha256": digest(source.read_bytes()),
              "stream_sha256": digest(stream.read_bytes()), "mux_sha256": digest(muxed.read_bytes()),
              "bitrate_bits_per_second": stream.stat().st_size * 8 * RATE / len(published),
              "x265_bitrate_bits_per_second": anchor.stat().st_size * 8 * RATE / len(published),
              "rtl_quality": score(visible, outputs["ffmpeg"]), "x265_quality": score(visible, anchor_decoded),
              "decoded_sha256": decoded, "mux_pts_dts_duration_1_30000": times, "frames": frames, "commands": commands}
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
