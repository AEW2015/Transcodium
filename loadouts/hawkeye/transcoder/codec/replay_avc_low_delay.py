#!/usr/bin/env python3
"""Replay one-reference AVC IDR/P RTL with a bit oracle and a stock decoder."""

import argparse
import os
from pathlib import Path
import re
import subprocess

import numpy as np

from avc_dc_reference import Bits, FRAME_BYTES, HEIGHT, WIDTH, escape
from generate_avc_headers import generate, nal, prefix, signed, unsigned
from replay_avc_dc import rate_file, reconstruction_psnr
from replay_prores import digest, save_json


def blocks(picture):
    offset = 0
    components = []
    for tile in (16, 8, 8):
        height, width = (HEIGHT, WIDTH) if tile == 16 else (HEIGHT // 2, WIDTH // 2)
        plane = np.frombuffer(picture, dtype=np.uint8, count=height * width, offset=offset).reshape(height, width)
        padded = np.pad(plane, ((0, -height % tile), (0, 0)), mode="edge")
        components.append(padded.reshape(68, tile, 120, tile).transpose(0, 2, 1, 3).reshape(8160, tile * tile))
        offset += height * width
    return np.concatenate(components, axis=1)


def coded_slices(path):
    return [unit for unit in re.split(rb"\x00\x00(?:\x00)?\x01", path.read_bytes())
            if unit and (unit[0] & 31) in (1, 5)]


def access_unit(current, reference, number, idr_id):
    if reference is None:
        header = prefix(idr_id, pcm_first=True)
        raw = bytearray(current[0])
        for block in current[1:]:
            raw.extend(b"\x0d\x00")
            raw.extend(block)
        raw.append(0x80)
        tail_zeros = len(header) - len(header.rstrip(b"\x00"))
        return header + bytes(escape(raw, tail_zeros)), 0

    header = unsigned(0) + unsigned(5) + unsigned(0) + f"{number:04b}" + "000" + signed(0) + unsigned(1)
    bits = Bits("")
    bits.append(header)
    matches = np.all(current == reference, axis=1)
    cursor = 0
    for index in np.flatnonzero(~matches):
        bits.append(unsigned(int(index) - cursor) + unsigned(30))
        bits.align()
        bits.data.extend(current[index])
        cursor = int(index) + 1
    if cursor != len(current):
        bits.append(unsigned(len(current) - cursor))
    bits.append("1")
    bits.align()
    return bytes(nal(0x09, b"\x30") + nal(0x41, bits.data)), int(matches.sum())


def directed(input_path, output):
    with input_path.open("rb") as stream:
        first, second, third = (stream.read(FRAME_BYTES) for _ in range(3))
    if len(third) != FRAME_BYTES:
        raise ValueError("Directed mode requires at least three normalized pictures")
    sparse = bytearray(first)
    # Exercise leading, internal and trailing skip runs and emulation prevention.
    sparse[WIDTH * 33 + 48 : WIDTH * 33 + 56] = b"\x00\x00\x01\x00\x00\x03\x00\x00"
    sparse[WIDTH * 519 + 1424] ^= 32
    last = bytearray(sparse)
    last[-1] ^= 64  # The final padded macroblock is PCM.
    output.write_bytes(b"".join((first, first, sparse, last, second, last, third, third, second, first, first)))
    return "NNNNFNNINRN"


def build_oracle(source, out, schedule):
    frames = []
    reference = None
    number, idr_id = 0, 0
    with source.open("rb") as pictures, (out / "oracle.h264").open("wb") as stream, \
            (out / "expected.i420").open("wb") as visible:
        for action in schedule:
            picture = pictures.read(FRAME_BYTES)
            current = blocks(picture)
            if action == "R":
                reference = None
                number, idr_id = 0, 0
            intra = reference is None or action == "I"
            payload, skip = access_unit(current, None if intra else reference, number, idr_id)
            frames.append({"action": action, "slice": "IDR" if intra else "P", "published": action != "F",
                           "frame_num": 0 if intra else number, "skipped_macroblocks": skip,
                           "pcm_macroblocks": len(current) - skip, "bytes": len(payload)})
            if action == "F":
                reference = None
            else:
                stream.write(payload)
                visible.write(picture)
                reference = current
                number = 1 if intra else (number + 1) % 16
                if intra:
                    idr_id ^= 1
    return frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("input", type=Path, help="Visible 1920x1080 8-bit planar I420")
    parser.add_argument("--verilator", type=Path, required=True)
    parser.add_argument("--ffmpeg", type=Path, required=True)
    parser.add_argument("--directed", action="store_true")
    parser.add_argument("--openh264-compatibility", action="store_true",
                        help="Retest the same slice data with level 5.2 metadata accepted by OpenH264")
    args = parser.parse_args()
    out, original, verilator, ffmpeg = (item.resolve() for item in (args.out, args.input, args.verilator, args.ffmpeg))
    size = original.stat().st_size
    if not size or size % FRAME_BYTES:
        parser.error("The input must contain whole visible 1080p I420 pictures")
    out.mkdir(parents=True)
    source = out / "directed.i420" if args.directed else original
    schedule = directed(original, source) if args.directed else "N" * (size // FRAME_BYTES)
    here = Path(__file__).resolve().parent
    generate(out / "avc_intra_pcm_headers.svh")
    frames = build_oracle(source, out, schedule)

    model = out / "obj"
    env = dict(os.environ)
    share = verilator.parents[1] / "share/verilator"
    if share.is_dir():
        env.setdefault("VERILATOR_ROOT", str(share))
        env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    build = [verilator, "--assert", "--cc", "--exe", "--build", "-j", "1", "--Mdir", model, "--top-module",
             "avc_low_delay1080", f"-I{out}", f"-I{here}", "-CFLAGS", "-DAVC_LOW_DELAY", here / "avc_low_delay1080.sv",
             here / "avc_intra_pcm_tb.cpp"]
    with (out / "build.log").open("wb") as log:
        subprocess.run(build, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    capture = out / "capture.h264"
    run = [model / "Vavc_low_delay1080", source, capture, schedule]
    trace = out / "trace.tsv"
    with trace.open("wb") as log:
        subprocess.run(run, stdout=log, check=True, timeout=600)
    stats = [tuple(map(int, line.split())) for line in trace.read_text().splitlines()]
    for i, ((sequence, coded_bytes, cycles), entry) in enumerate(zip(stats, frames, strict=True)):
        if sequence != i or coded_bytes != entry["bytes"]:
            raise ValueError(f"IDR/P picture length differed at {i}: RTL {coded_bytes}, oracle {entry}")
        entry["rtl_cycles"] = cycles
    if digest(capture) != digest(out / "oracle.h264"):
        raise ValueError("RTL elementary stream differed from the independent slice oracle")

    common = [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror"]
    decoded = out / "decoded.i420"
    decode = [*common, "-threads", "1", "-c:v", "h264", "-i", capture, "-map", "0:v:0",
              "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-f", "rawvideo", decoded]
    subprocess.run(decode, check=True)
    if digest(decoded) != digest(out / "expected.i420"):
        raise ValueError("Stock decoder differed from the reference surfaces")
    commands = [build, run, decode]
    secondary = None
    if args.openh264_compatibility:
        compat = out / "openh264-level52.h264"
        compat_pixels = out / "openh264-decoded.i420"
        relabel = [*common, "-i", capture, "-c", "copy", "-bsf:v", "h264_metadata=level=5.2", "-f", "h264", compat]
        independent = [*common, "-c:v", "libopenh264", "-i", compat, "-map", "0:v:0", "-fps_mode", "passthrough",
                       "-pix_fmt", "yuv420p", "-f", "rawvideo", compat_pixels]
        subprocess.run(relabel, check=True)
        if coded_slices(compat) != coded_slices(capture):
            raise ValueError("OpenH264 compatibility preprocessing changed the coded slice data")
        subprocess.run(independent, check=True)
        secondary = {"file_sha256": digest(compat), "decoded_sha256": digest(compat_pixels),
                     "scope": "SPS level patched to 5.2 for decoder compatibility; level conformance untested"}
        if secondary["decoded_sha256"] != digest(decoded):
            raise ValueError("OpenH264 and the stock decoder reconstructed different pictures")
        commands.extend((relabel, independent))

    inspect = [ffmpeg, "-nostdin", "-hide_banner", "-v", "info", "-xerror", "-i", capture, "-map", "0:v:0",
               "-c", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"]
    header_log = out / "headers.log"
    with header_log.open("wb") as log:
        subprocess.run(inspect, stderr=log, check=True)
    headers = header_log.read_text()
    published = [entry for entry in frames if entry["published"]]
    fields = {
        field: list(map(int, re.findall(rf"\b{field}\s+\d+\s+=\s+(\d+)", headers)))
        for field in ("slice_type", "frame_num", "max_num_ref_frames", "disable_deblocking_filter_idc")
    }
    if fields["slice_type"] != [7 if entry["slice"] == "IDR" else 5 for entry in published]:
        raise ValueError("Unexpected slice type progression")
    if fields["frame_num"] != [entry["frame_num"] for entry in published]:
        raise ValueError("Unexpected frame number progression")
    if set(fields["max_num_ref_frames"]) != {1}:
        raise ValueError("Expected a single AVC reference frame")
    if fields["disable_deblocking_filter_idc"] != [1] * len(published):
        raise ValueError("Expected disabled deblocking at each slice")

    muxed = out / "capture.mp4"
    mux = [*common, "-r", "30", "-i", capture, "-map", "0:v:0", "-c", "copy",
           "-video_track_timescale", "30000", muxed]
    scan = [*common, "-copyts", "-i", muxed, "-map", "0:v:0", "-c", "copy", "-f", "framehash", "-"]
    subprocess.run(mux, check=True)
    outputs = subprocess.check_output(scan, text=True)
    times = [list(map(int, line.split(",")[1:4])) for line in outputs.splitlines() if line and line[0] != "#"]
    if "#tb 0: 1/30000" not in outputs or times != [[i * 1000, i * 1000, 1000] for i in range(len(published))]:
        raise ValueError("Muxed low-delay AVC changed the surviving picture order")
    idr_indices = [i for i, frame in enumerate(published) if frame["slice"] == "IDR"]
    forced = ",".join(f"{i / 30:.9f}" for i in idr_indices)
    anchor, anchor_decoded = out / "x264-qp24.h264", out / "x264-decoded.i420"
    encode_anchor = [*common, "-f", "rawvideo", "-pixel_format", "yuv420p", "-video_size", f"{WIDTH}x{HEIGHT}",
                     "-framerate", "30", "-i", out / "expected.i420", "-c:v", "libx264", "-profile:v", "baseline",
                     "-preset", "fast", "-threads:v", "1", "-qp", "24", "-x264-params",
                     "cabac=0:ref=1:keyint=250:min-keyint=1:bframes=0:ipratio=1:aq-mode=0:open-gop=0:scenecut=0:aud=1",
                     "-force_key_frames", forced, "-forced-idr", "1", "-f", "h264", anchor]
    decode_anchor = [ffmpeg, "-nostdin", "-hide_banner", "-v", "info", "-xerror", "-c:v", "h264", "-i", anchor,
                     "-vf", "showinfo", "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-f", "rawvideo", anchor_decoded]
    subprocess.run(encode_anchor, check=True)
    with (out / "x264-decode.log").open("wb") as log:
        subprocess.run(decode_anchor, stderr=log, check=True)
    anchor_types = re.findall(r"\btype:([IPB])\b", (out / "x264-decode.log").read_text())
    if anchor_types != ["I" if frame["slice"] == "IDR" else "P" for frame in published]:
        raise ValueError("x264 anchor used a different picture-type schedule")
    reference = out / "expected.i420"
    comparison = {
        "rtl": {**rate_file(capture, len(published)), **reconstruction_psnr(reference, decoded)},
        "x264": {**rate_file(anchor, len(published)), **reconstruction_psnr(reference, anchor_decoded)},
    }
    save_json(out / "result.json", {
        "scope": "Progressive 1080p30 Constrained Baseline IDR/P, QP24 signaled, exact zero-motion skip/PCM",
        "source_sha256": digest(original), "replay_source_sha256": digest(source),
        "capture_sha256": digest(capture), "decoded_sha256": digest(decoded), "muxed_sha256": digest(muxed),
        "output_bitrate_bits_per_second": capture.stat().st_size * 240 / len(published), "openh264": secondary,
        "mux_dts_pts_duration_1_30000": times, "avc_header_fields": fields, "frames": frames, "comparison": comparison,
        "commands": [list(map(str, command)) for command in (*commands, inspect, mux, scan, encode_anchor, decode_anchor)],
    })


if __name__ == "__main__":
    main()
