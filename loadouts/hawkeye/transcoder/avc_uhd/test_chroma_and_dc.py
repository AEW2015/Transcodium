#!/usr/bin/env python3
"""Check H.264 4:2:0 chroma prediction and the Intra_16x16/chroma DC paths."""

import argparse
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from test_display_order import simulate, simulator_options
from test_reconstruct_block import pack
from scaling.verify_scaling_lists import expected_from_trace, zigzag


def chroma_reference(mode, top_mask, left_mask, corner_ok, top, left, corner):
    if mode == 1 and left_mask == 3:
        return False, [value for value in left for _ in range(8)]
    if mode == 2 and top_mask == 3:
        return False, top * 8
    if mode == 3 and top_mask == left_mask == 3 and corner_ok:
        gradients = []
        for edge in (top, left):
            before = [corner, *edge[:3]][::-1]
            steps = (i * (p - q) for i, (p, q) in enumerate(zip(edge[4:], before, strict=True), 1))
            gradients.append((sum(steps) * 34 + 32) // 64)
        return False, [min(255, max(0, (16 * (top[7] + left[7]) + bx * gradients[0] + by * gradients[1] + 16) // 32))
                       for by in range(-3, 5) for bx in range(-3, 5)]
    if mode != 0:
        return True, [0] * 64

    pixels = [0] * 64
    for y in range(2):
        for x in range(2):
            top_segment = top[x*4:x*4+4] if top_mask & (1 << x) else []
            left_segment = left[y*4:y*4+4] if left_mask & (1 << y) else []
            if (x, y) == (1, 0):
                edge = top_segment or left_segment
            elif (x, y) == (0, 1):
                edge = left_segment or top_segment
            else:
                edge = top_segment + left_segment
            dc = (sum(edge) + len(edge) // 2) // len(edge) if edge else 128
            for row in range(y*4, y*4+4):
                pixels[row*8+x*4:row*8+x*4+4] = [dc] * 4
    return False, pixels


def check_chroma(root, args):
    rng = Random(94202)
    inputs, expected = root / "chroma-in.hex", root / "chroma-out.hex"
    with inputs.open("w") as source, expected.open("w") as reference:
        for index in range(512):
            control = index % 128
            mode, top_mask, left_mask, corner_ok = control >> 5, (control >> 3) & 3, (control >> 1) & 3, control & 1
            top, left = ([rng.randrange(256) for _ in range(8)] for _ in range(2))
            corner = rng.randrange(256)
            if index in (127, 255):
                top = left = [255] * 4 + [0] * 4 if index == 127 else [0] * 4 + [255] * 4
            error, pixels = chroma_reference(mode, top_mask, left_mask, corner_ok, top, left, corner)
            source.write(f"{control:02x}{corner:02x}" + pack(top, 8) + pack(left, 8) + "\n")
            reference.write(f"{int(error):x}" + pack(pixels, 8) + "\n")
    simulate("avc_uhd_chroma_intra_predict", root, args, f"+INPUTS={inputs}", f"+EXPECTED={expected}")


def scaled_dc(levels, chroma, qp, weight):
    kernel = ((1, 1), (1, -1)) if chroma else ((1, 1, 1, 1), (1, 1, -1, -1), (1, -1, -1, 1), (1, -1, 1, -1))
    size = len(kernel)
    factor = weight * (10, 11, 13, 14, 16, 18)[qp % 6]
    for y in range(size):
        for x in range(size):
            value = sum(kernel[y][row] * levels[row*size+col] * kernel[col][x]
                        for row in range(size) for col in range(size))
            product = value * factor * (2 ** (qp // 6))
            scaled = product // 32 if chroma else (product + 32) // 64
            error = qp > 51 or weight == 0 or not (-32768 <= value <= 32767 and -32768 <= scaled <= 32767)
            yield int(error) << 16 | (0 if error else scaled & 0xFFFF)


def directed_dc_cases():
    rng = Random(1704)
    for index in range(2048):
        chroma, qp = index & 1, (index // 2) % 64
        weight = (16, 1, 39, 255, 16, 0)[(index // 128) % 6]
        radius = (32, 128, 32768)[(index // 128) % 3]
        yield chroma, qp, weight, [rng.randrange(-radius, radius) for _ in range(16)]


def sony_dc_cases(level_path, trace_path):
    capture = json.loads(level_path.read_text())
    scan = capture["scan_to_raster"]
    if scan != zigzag(4):
        raise ValueError("Sony levels must be in the H.264 progressive 4×4 scan")
    weights = {
        pps: next(weight for matrix, _, raster, weight in rows if matrix == raster == 0)
        for pps, (_, _, rows) in expected_from_trace(trace_path).items()
    }
    blocks = capture["blocks"]
    if len(blocks) != 143 or len({(block["au"], block["first_mb"]) for block in blocks}) != len(blocks):
        raise ValueError("Sony replay requires the 143 distinct original first I16 macroblocks")
    for block in blocks:
        levels = [0] * 16
        for index, value in zip(scan, block["levels_scan"], strict=True):
            levels[index] = value
        yield 0, block["mb_qpy"], weights[block["pps_id"]], levels


def check_dc(root, args, cases, count, *, require_valid=False):
    inputs, expected = root / "dc-in.hex", root / "dc-out.hex"
    with inputs.open("w") as source, expected.open("w") as reference:
        for chroma, qp, weight, levels in cases:
            values = list(scaled_dc(levels, chroma, qp, weight))
            if require_valid and any(value >> 16 for value in values):
                raise ValueError("original Sony block exceeds the supported DC range")
            response = sum(value << (17*position) for position, value in enumerate(values))
            source.write(f"{chroma * 64 + qp:02x}{weight:02x}" + pack(levels, 16) + "\n")
            reference.write(f"{response:068x}\n")
    simulate("avc_uhd_dc_transform", root, args, f"+INPUTS={inputs}", f"+EXPECTED={expected}", f"+CASES={count}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    simulator_options(parser)
    parser.add_argument("--sony-i16", type=Path, nargs=2, metavar=("LEVELS", "FFMPEG_TRACE"),
                        help="also check the original normalized Sony I16 levels and active PPS weights")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="hawkeye-avc-chroma-") as temporary:
        root = Path(temporary)
        check_chroma(root, args)
        check_dc(root, args, directed_dc_cases(), 2048)
        if args.sony_i16:
            check_dc(root, args, sony_dc_cases(*args.sony_i16), 143, require_valid=True)


if __name__ == "__main__":
    main()
