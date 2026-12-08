#!/usr/bin/env python3
"""Check H.264 inverse transforms, prediction addition and saturation."""

import argparse
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from test_display_order import simulate, simulator_options


def inverse4(row):
    a, b, c, d = row
    return a + b + c + d // 2, a + b // 2 - c - d, a - b // 2 - c + d, a - b + c - d // 2


def inverse8(row):
    a, b, c, d, e, f, g, h = row
    even = (a + e + c + g // 2, a - e + c // 2 - g,
            a - e - c // 2 + g, a + e - c - g // 2)
    t0 = f - d - h - h // 2
    t1 = b + h - d - d // 2
    t2 = h + f - b + f // 2
    t3 = d + f + b + b // 2
    odd = (t3 - t0 // 4, t1 // 4 - t2, t1 + t2 // 4, t0 + t3 // 4)
    return tuple(x + y for x, y in zip(even, odd, strict=True)) + tuple(
        x - y for x, y in zip(reversed(even), reversed(odd), strict=True))


def reconstructed(coefficients, prediction, size):
    kernel = inverse4 if size == 4 else inverse8
    rows = (kernel(coefficients[offset:offset + size]) for offset in range(0, size * size, size))
    columns = tuple(map(kernel, zip(*rows, strict=True)))
    return [min(255, max(0, p + (v + 32) // 64))
            for p, v in zip(prediction, (v for row in zip(*columns, strict=True) for v in row), strict=True)]


def pack(values, bits):
    mask = (1 << bits) - 1
    return "".join(f"{value & mask:0{bits//4}x}" for value in reversed(values))


def replay(root, args, size):
    rng = Random(10204 + size)
    count = size * size
    vector_path = root / f"vectors-{size}.hex"
    with vector_path.open("w") as vectors:
        for case in range(4096):
            predictor = [rng.randrange(256) for _ in range(count)]
            if case <= count * 6:
                coefficients = [0] * count
                if case:
                    basis, amplitude = divmod(case - 1, 6)
                    coefficients[basis] = (-32768, -129, -3, 1, 127, 32767)[amplitude]
            else:
                radius = (31, 255, 4095, 32768)[case % 4]
                coefficients = [rng.randrange(-radius, radius) if rng.randrange(3) == 0 else 0 for _ in range(count)]
            expected = reconstructed(coefficients, predictor, size)
            vectors.write(pack(coefficients, 16) + pack(predictor, 8) + pack(expected, 8) + "\n")
    simulate("avc_uhd_reconstruct_block", root, args, f"+VECTORS={vector_path}", parameters=(f"SIZE={size}",))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    simulator_options(parser)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="hawkeye-avc-reconstruct-") as temporary:
        root = Path(temporary)
        for size in (4, 8):
            replay(root, args, size)


if __name__ == "__main__":
    main()
