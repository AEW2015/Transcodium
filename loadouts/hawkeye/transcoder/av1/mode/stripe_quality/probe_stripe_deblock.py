#!/usr/bin/env python3
"""Measure decoder deblocking with the exact same q88 tile payload."""

import argparse
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from profile_stripe_tiles import SCALER_FRAME_SHA
from run_stripe_quality import AV1, FRAME_BYTES, digest, file_prefix_digest
from score_captured_stripe import decoded_digest, score


Q88_PACKET_SHA = "9bbb0de5e40c219f6d358aeca1fe60c1b42e4442831aed6be5fdaa2a4f2d49f2"
LEVELS = (0, 8, 16, 24, 32)
FPS = Fraction(30000, 1001)
QINDEX = 88


def leb128(length):
    out = bytearray()
    while length >= 128:
        out.append((length & 0x7f) | 0x80)
        length >>= 7
    out.append(length)
    return bytes(out)


def frame_with_strength(prefix, body, level):
    # The pinned frame has 37 bits through quantization syntax, 12 zero
    # luma filter bits, then seven tail bits including the default delta flag.
    bits = "".join(f"{octet:08b}" for octet in prefix[:7])
    if len(prefix) != 8 or prefix[7] != 0 or bits[23:31] != f"{QINDEX:08b}" or bits[37:56] != "0" * 12 + "0001001":
        raise ValueError("unexpected fixed q88 frame header or tile group syntax")
    if not level:
        return prefix + body
    # A nonzero luma strength exposes two additional six-bit chroma
    # strength fields. Preserve the existing tail and tile group header.
    strength = f"{level:06b}" * 2 + "0" * 12
    frame = bits[:37] + strength + bits[49:56]
    frame += "0" * (-len(frame) % 8)
    return int(frame, 2).to_bytes(len(frame) // 8, "big") + prefix[7:] + body


def inspect_header(ffmpeg, packet, level, work):
    trace = subprocess.run([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "info", "-xerror", "-f", "obu", "-i", packet,
                            "-map", "0:v:0", "-c", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=True).stdout
    qindices = re.findall(r"\bbase_q_idx\s+\d+\s+=\s+(\d+)", trace)
    strengths = {int(i): int(value) for i, value in re.findall(r"loop_filter_level\[(\d+)\]\s+\d+\s+=\s+(\d+)", trace)}
    expected = {0: level, 1: level, 2: 0, 3: 0} if level else {0: 0, 1: 0}
    cdef = set(re.findall(r"\benable_cdef\s+\d+\s+=\s+(\d+)", trace))
    restoration = set(re.findall(r"\benable_restoration\s+\d+\s+=\s+(\d+)", trace))
    if qindices != [str(QINDEX)] or strengths != expected or cdef != {"0"} or restoration != {"0"}:
        raise ValueError("stock parser did not confirm the requested filter-only change")
    (work / "headers.log").write_text(trace)
    return {"y_vertical": level, "y_horizontal": level, "cb": 0, "cr": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("nv12", "q88_obu", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", type=lambda value: Path(value).absolute(), required=True)
    args = parser.parse_args()
    if file_prefix_digest(args.nv12, FRAME_BYTES) != SCALER_FRAME_SHA or digest(args.q88_obu) != Q88_PACKET_SHA:
        raise ValueError("expected the frozen first scaler picture and q88 AV1 packet")
    obus = run_path(str(AV1 / "scan/replay_lossy_range.py"))["obus"]
    parts = list(obus(args.q88_obu.read_bytes()))
    if [kind for kind, _, _ in parts] != [2, 1, 6]:
        raise ValueError("expected one temporal delimiter, sequence and frame OBU")
    _, frame_header, payload = parts[-1]
    unchanged = b"".join(header + data for _, header, data in parts[:-1])
    prefix, tile_group = payload[:8], payload[8:]
    args.output.mkdir(mode=0o700)
    result = {"scope": "AV1 decoder deblocking sensitivity with unchanged q88 coded tiles",
              "physical_hardware": False, "header_rewrite_only": True, "frames": 1, "qindex": QINDEX,
              "original_packet_sha256": Q88_PACKET_SHA, "scaler_frame_sha256": SCALER_FRAME_SHA,
              "tile_group_bytes": len(tile_group), "tile_group_sha256": sha256(tile_group).hexdigest(),
              "ffmpeg_sha256": digest(args.ffmpeg), "cdef": False, "restoration": False, "levels": []}
    for level in LEVELS:
        work = args.output / f"level-{level}"
        work.mkdir()
        packet = work / "camera.obu"
        data = frame_with_strength(prefix, tile_group, level)
        packet.write_bytes(unchanged + frame_header[:1] + leb128(len(data)) + data)
        if not level and digest(packet) != Q88_PACKET_SHA:
            raise ValueError("zero-level control does not reproduce the original q88 packet")
        settings = inspect_header(args.ffmpeg, packet, level, work)
        decoded = {codec: decoded_digest(args.ffmpeg, codec, packet, FRAME_BYTES) for codec in ("libdav1d", "libaom-av1")}
        if len(set(decoded.values())) != 1:
            raise ValueError(f"stock decoders disagree at deblocking level {level}")
        metrics = score(args.ffmpeg, packet, args.nv12, work, 1, FPS)
        result["levels"].append({"filter_strengths": settings, "packet_bytes": packet.stat().st_size,
                                 "packet_sha256": digest(packet), "stock_decoded_i420_sha256": decoded, **metrics})
    (args.output / "result.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
