#!/usr/bin/env python3
"""Check all four H.264 16×16 luma predictions under backpressure."""

import argparse
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from test_display_order import simulate, simulator_options
from test_reconstruct_block import pack


def predict(mode, top_valid, left_valid, corner_valid, top, left, corner):
    if mode == 0 and top_valid:
        return False, top * 16
    if mode == 1 and left_valid:
        return False, [sample for sample in left for _ in range(16)]
    if mode == 2:
        neighbors = (top if top_valid else []) + (left if left_valid else [])
        dc = (sum(neighbors) + len(neighbors) // 2) // len(neighbors) if neighbors else 128
        return False, [dc] * 256
    if mode == 3 and top_valid and left_valid and corner_valid:
        def slope(edge):
            reflected = [corner, *edge[:7]][::-1]
            return (32 + 5 * sum(index * (a - b) for index, (a, b) in
                                 enumerate(zip(edge[8:], reflected, strict=True), 1))) // 64

        anchor = 16 * (top[-1] + left[-1])
        horizontal, vertical = slope(top), slope(left)
        return False, [max(0, min(255, (anchor + horizontal * x + vertical * y + 16) // 32))
                       for y in range(-7, 9) for x in range(-7, 9)]
    return True, [0] * 256


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    simulator_options(parser)
    args = parser.parse_args()
    rng = Random(11272)
    with TemporaryDirectory(prefix="hawkeye-avc-predict-") as temporary:
        root = Path(temporary)
        inputs, expected = root / "input.hex", root / "expected.hex"
        with inputs.open("w") as source, expected.open("w") as reference:
            for index in range(1024):
                control = index % 32
                mode = control >> 3
                top_valid, left_valid, corner_valid = (bool(control & flag) for flag in (4, 2, 1))
                top = [rng.randrange(256) for _ in range(16)]
                left = [rng.randrange(256) for _ in range(16)]
                corner = rng.randrange(256)
                if index in (31, 63):
                    top = left = [255] * 8 + [0] * 8 if index == 31 else [0] * 8 + [255] * 8
                error, pixels = predict(mode, top_valid, left_valid, corner_valid, top, left, corner)
                source.write(f"{control:02x}{corner:02x}" + pack(top, 8) + pack(left, 8) + "\n")
                reference.write(f"{int(error):x}" + pack(pixels, 8) + "\n")
        simulate("avc_uhd_intra16_predict", root, args, f"+INPUTS={inputs}", f"+EXPECTED={expected}")


if __name__ == "__main__":
    main()
