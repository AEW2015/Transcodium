#!/usr/bin/env python3
"""Build an all-PCM HEVC Main quality reference with one 16x16 CTU per block."""

import argparse
import json
from pathlib import Path
import re

from hevc_viewport_fixture import PREFIX, context, encode, escape_rbsp, update

SIDE = 16


def ue(value):
    bits = f"{value + 1:b}"
    return "0" * (len(bits) - 1) + bits


def bytes_to_bits(raw):
    return "".join(f"{byte:08b}" for byte in raw)


def bits_to_bytes(bits):
    bits += "0" * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits) // 8, "big")


def pcm_prefix(width, height):
    coded_height = (height + SIDE - 1) // SIDE * SIDE
    video, sequence, picture, slice_header = re.split(rb"\x00\x00(?:\x00)?\x01", PREFIX)[1:]
    vps = bytes_to_bits(video.replace(b"\x00\x00\x03", b"\x00\x00"))
    sps = bytes_to_bits(sequence.replace(b"\x00\x00\x03", b"\x00\x00"))
    assert sps[124:153] == ue(128) + ue(64) + "0"
    assert sps[185:188] == "000" and sps[275] == "1"
    # High tier level 6.2 accommodates the high-rate PCM diagnostic.
    level = f"{186:08b}"
    vps = vps[:50] + "1" + vps[51:136] + level + vps[144:168]
    sps_head = sps[:26] + "1" + sps[27:112] + level + sps[120:124]
    dimensions = ue(width) + ue(coded_height)
    crop = "0"
    if coded_height != height:
        crop = "1" + ue(0) + ue(0) + ue(0) + ue((coded_height - height) // 2)
    # 8-bit luma/chroma, minimum PCM size 8, maximum 16, filter bypass.
    pcm = "1" + "0111" * 2 + ue(0) + ue(1) + "1"
    sequence = bits_to_bytes(sps_head + dimensions + crop + sps[153:187] + pcm + sps[188:276])
    return b"\x00\x00\x00\x01".join((b"", escape_rbsp(bits_to_bytes(vps)),
                                       escape_rbsp(sequence), picture, slice_header))


def picture_payload(source, width, height):
    coded_height = (height + SIDE - 1) // SIDE * SIDE
    assert len(source) == width * height * 3 // 2
    planes = []
    source_offset = 0
    for scale in (1, 2, 2):
        stride = width // scale
        size = stride * (height // scale)
        padding = stride * ((coded_height - height) // scale)
        planes.append(source[source_offset:source_offset + size] + b"\x80" * padding)
        source_offset += size

    split_context = context(139)
    payload = bytearray()
    fragments = []
    for y in range(0, coded_height, SIDE):
        for x in range(0, width, SIDE):
            # A PCM block terminates and restarts the arithmetic engine. Its
            # context update survives into the next block of the same slice.
            bins = [(2, 0, 0, 0)] if x or y else []
            bins.extend(((0, *split_context, 0), (2, 0, 0, 1)))
            fragment = bytes(encode(bins))
            fragments.append(fragment)
            payload.extend(fragment)
            split_context = update(split_context, 0)
            for plane, scale in zip(planes, (1, 2, 2), strict=True):
                stride = width // scale
                side = SIDE // scale
                for local_y in range(side):
                    start = (y // scale + local_y) * stride + x // scale
                    payload.extend(plane[start:start + side])
    tail = bytes(encode([(2, 0, 0, 1)]))
    payload.extend(tail)
    return bytes(payload), fragments, tail


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("width", type=int)
    parser.add_argument("height", type=int)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.width < SIDE or args.width % SIDE or args.height < SIDE or args.height % 2:
        parser.error("Supply even-height I420 with width divisible by 16")
    with args.source.open("rb") as stream:
        source = stream.read(args.width * args.height * 3 // 2)
    prefix = pcm_prefix(args.width, args.height)
    payload, fragments, tail = picture_payload(source, args.width, args.height)
    output = prefix + escape_rbsp(payload)
    args.output.write_bytes(output)
    steady_start = len(fragments) - 1
    while steady_start > 0 and fragments[steady_start - 1] == fragments[-1]:
        steady_start -= 1
    print(json.dumps({"bytes": len(output), "ctus": len(fragments), "prefix": prefix.hex(),
                      "start_fragments": [fragment.hex() for fragment in fragments[:steady_start + 1]],
                      "steady_from_ctu": steady_start, "tail": tail.hex()}, indent=2))


if __name__ == "__main__":
    main()
