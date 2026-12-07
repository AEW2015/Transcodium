"""Prepare an externally supplied closed UHD playlist for the native capture tool."""

import argparse
from array import array
import json
from pathlib import Path
import subprocess
import sys

from fixtures import FFMPEG, START, digest, plane_hashes, scale_nv12

WIDTH, HEIGHT = 3840, 2160
LUMA = WIDTH * HEIGHT
CAPACITY = {"hevc": 192 * 1024, "prores": 4 * 1024 * 1024}


def prores_nv12(frame):
    samples = array("H")
    samples.frombytes(frame)
    if sys.byteorder == "big":
        samples.byteswap()
    y = bytes(min(255, (sample + 2) >> 2) for sample in samples[:LUMA])
    u, v = samples[LUMA:LUMA * 3 // 2], samples[LUMA * 3 // 2:]
    uv = bytearray()
    for start in range(0, len(u), WIDTH):
        end = start + WIDTH // 2
        for u0, u1, v0, v1 in zip(u[start:end], u[end:end + WIDTH // 2],
                                   v[start:end], v[end:end + WIDTH // 2]):
            uv.extend((min(255, (u0 + u1 + 4) >> 3), min(255, (v0 + v1 + 4) >> 3)))
    return y + uv


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("codec", choices=CAPACITY)
    parser.add_argument("source", type=Path, help="Raw Annex B HEVC or ProRes 422 Standard MOV")
    parser.add_argument("output", type=Path)
    parser.add_argument("--prores-packet-limit", type=int)
    args = parser.parse_args()
    prores = args.codec == "prores"
    limit = CAPACITY[args.codec]
    if args.prores_packet_limit is not None:
        if not prores or not 0 < args.prores_packet_limit <= 8 * 1024 * 1024:
            parser.error("the ProRes packet limit must be in 1..8388608 with ProRes input")
        limit = args.prores_packet_limit
    input_format = [] if prores else ["-f", "hevc"]
    probe = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", *input_format, "-select_streams", "v:0",
        "-show_entries", "stream=codec_name,profile,width,height,pix_fmt:packet=pos,size",
        "-show_packets", "-of", "json", str(args.source),
    ]))
    stream, = probe["streams"]
    pixel_format = "yuv422p10le" if prores else "yuv420p"
    if (stream["codec_name"], stream["width"], stream["height"], stream["pix_fmt"]) != (
        args.codec, WIDTH, HEIGHT, pixel_format
    ):
        raise ValueError("Unexpected codec, resolution or pixel format")
    if prores and stream["profile"] != "Standard":
        raise ValueError("ProRes input must use the Standard profile")

    payload = bytearray()
    units = []
    with args.source.open("rb") as source:
        for packet in probe["packets"]:
            source.seek(int(packet["pos"]))
            size = int(packet["size"])
            if not 0 < size <= limit:
                raise ValueError(f"Picture of {size} bytes exceeds the {limit:,}-byte {args.codec} slot")
            data = source.read(size)
            if len(data) != size:
                raise ValueError("Truncated packet")
            unit = {"offset": len(payload), "size": size, "pts": len(units)}
            if not prores:
                types = [(data[m.end()] >> 1) & 63 for m in START.finditer(data) if m.end() + 1 < size]
                if sum(t < 32 for t in types) != 1 or (not units and not {19, 20}.intersection(types)):
                    raise ValueError("Expected one VCL unit per packet and an initial IDR")
                unit["nal_types"] = types
            units.append(unit)
            payload.extend(data)
    if not units:
        raise ValueError("Empty source playlist")

    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "input.bin").write_bytes(payload)
    sample_format = "yuv422p10le" if prores else "nv12"
    frame_size = LUMA * 4 if prores else LUMA * 3 // 2
    command = FFMPEG + ["-v", "error", *input_format, "-c:v", args.codec, "-i", str(args.source),
                        "-map", "0:v:0", "-pix_fmt", sample_format, "-f", "rawvideo", "-"]
    with (args.output / "scaled.nv12").open("wb") as golden, subprocess.Popen(
        command, stdout=subprocess.PIPE
    ) as decoder:
        try:
            for unit in units:
                frame = decoder.stdout.read(frame_size)
                if len(frame) != frame_size:
                    raise ValueError("Short source reconstruction")
                scaled = scale_nv12(prores_nv12(frame) if prores else frame, WIDTH, HEIGHT)
                unit["scaled"] = plane_hashes(scaled, WIDTH // 2, HEIGHT // 2)
                golden.write(scaled)
            if decoder.stdout.read(1) or decoder.wait():
                raise ValueError("Stock decode failed or packet and picture counts differ")
        finally:
            if decoder.poll() is None:
                decoder.kill()
    (args.output / "manifest.json").write_text(json.dumps({
        "schema": 1, "input_codec": args.codec, "input_sha256": digest(payload),
        "time_base": [1, 30], "access_units": units,
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
