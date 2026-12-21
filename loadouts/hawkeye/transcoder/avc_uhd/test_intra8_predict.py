#!/usr/bin/env python3
"""Compare all nine H.264 8×8 luma prediction directions with the spec."""

import argparse
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from test_display_order import simulate, simulator_options
from test_reconstruct_block import pack, reconstructed


def avg3(before, center, after):
    return (before + center + center + after + 2) // 4


def average_pair(a, b):
    return (a + b + 1) // 2


def reference(mode, top_ok, upper_right_ok, left_ok, corner_ok, above, beside, corner):
    if (mode > 8 or mode in (0, 3, 7) and not top_ok or mode in (1, 8) and not left_ok or
            mode in (4, 5, 6) and not (top_ok and left_ok and corner_ok)):
        return True, [0] * 64

    if not upper_right_ok:
        above = above[:8] + [above[7]] * 8

    def filtered(edge):
        values = [corner if corner_ok else edge[0], *edge, edge[-1]]
        return [avg3(a, b, c) for a, b, c in zip(values, values[1:], values[2:])]

    top, left = filtered(above), filtered(beside)
    center = avg3(above[0] if top_ok else corner, corner, beside[0] if left_ok else corner)
    neighbors = (top[:8] if top_ok else []) + (left if left_ok else [])
    dc = (sum(neighbors) + len(neighbors) // 2) // len(neighbors) if neighbors else 128

    def directional_toward(vertical, horizontal, x, y):
        z = 2 * x - y
        edge = [center, *horizontal]
        if z >= 0:
            k = x - y // 2
            if z % 2:
                return avg3(edge[k-1], edge[k], edge[k+1])
            return average_pair(edge[k], edge[k+1])
        if z == -1:
            return avg3(vertical[0], center, horizontal[0])
        edge = [center, *vertical]
        return avg3(edge[-z], edge[-z-1], edge[-z-2])

    def pixel(x, y):
        if mode == 0:
            return top[x]
        if mode == 1:
            return left[y]
        if mode == 2:
            return dc
        if mode == 3:
            if x == y == 7:
                return avg3(top[14], top[15], top[15])
            return avg3(*top[x+y:x+y+3])
        if mode == 4:
            if x == y:
                return avg3(top[0], center, left[0])
            distance = abs(x - y)
            edge = [center, *(top if x > y else left)]
            return avg3(*edge[distance-1:distance+2])
        if mode == 5:
            return directional_toward(left, top, x, y)
        if mode == 6:
            return directional_toward(top, left, y, x)
        if mode == 7:
            k = x + y // 2
            return avg3(*top[k:k+3]) if y % 2 else average_pair(*top[k:k+2])
        z = x + 2 * y
        if z == 13:
            return avg3(left[6], left[7], left[7])
        if z > 13:
            return left[7]
        k = y + x // 2
        return avg3(*left[k:k+3]) if z % 2 else average_pair(*left[k:k+2])

    return False, [pixel(x, y) for y in range(8) for x in range(8)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    simulator_options(parser)
    args = parser.parse_args()
    rng = Random(11082)
    residual_rng = Random(54318)
    with TemporaryDirectory(prefix="hawkeye-avc-intra8-") as temporary:
        root = Path(temporary)
        inputs, expected = root / "input.hex", root / "expected.hex"
        recon_inputs, recon_expected = root / "recon-in.hex", root / "recon-expected.hex"
        with (inputs.open("w") as source, expected.open("w") as prediction,
              recon_inputs.open("w") as residual_input, recon_expected.open("w") as reconstruction):
            for index in range(1024):
                control = index % 256
                top, left = ([rng.randrange(256) for _ in range(size)] for size in (16, 8))
                corner = rng.randrange(256)
                flags = [bool(control & bit) for bit in (8, 4, 2, 1)]
                error, pixels = reference(control >> 4, *flags, top, left, corner)
                command = f"{control:02x}{corner:02x}" + pack(top, 8) + pack(left, 8)
                source.write(command + "\n")
                prediction.write(f"{int(error):x}" + pack(pixels, 8) + "\n")
                coefficients = [residual_rng.randrange(-3072, 3072) if residual_rng.randrange(3) == 0 else 0 for _ in range(64)]
                result = pixels if error else reconstructed(coefficients, pixels, size=8)
                residual_input.write(command + pack(coefficients, 16) + "\n")
                reconstruction.write(f"{int(error):x}" + pack(result, 8) + "\n")
        simulate("avc_uhd_intra8_predict", root, args, f"+INPUTS={inputs}", f"+EXPECTED={expected}")
        simulate("avc_uhd_intra8_reconstruct", root, args, f"+INPUTS={recon_inputs}",
                 f"+EXPECTED={recon_expected}", sources=("avc_uhd_intra8_predict.sv", "avc_uhd_reconstruct_block.sv"))


if __name__ == "__main__":
    main()
