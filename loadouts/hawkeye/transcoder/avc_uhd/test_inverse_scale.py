#!/usr/bin/env python3
"""Check H.264 weighted 4×4 and 8×8 residual coefficient scaling."""

import argparse
from itertools import product
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from test_display_order import simulate, simulator_options


NORMAL4 = ((10, 16, 13), (11, 18, 14), (13, 20, 16), (14, 23, 18), (16, 25, 20), (18, 29, 23))
NORMAL8 = ((20, 18, 32, 19, 25, 24), (22, 19, 35, 21, 28, 26), (26, 23, 42, 24, 33, 31),
           (28, 25, 45, 26, 35, 33), (32, 28, 51, 30, 40, 38), (36, 32, 58, 34, 46, 43))
CLASSES4 = ((0, 2), (2, 1))
CLASSES8 = ((0, 3, 4, 3), (3, 1, 5, 1), (4, 5, 2, 5), (3, 1, 5, 1))


def expected(size, prescaled, row, column, qp, weight, level):
    if qp > 51 or row >= size or column >= size:
        return 1, 0
    if prescaled:
        return (1, 0) if size != 4 or row or column else (0, level)
    if not weight:
        return 1, 0
    quotient, remainder = divmod(qp, 6)
    if size == 4:
        scale = NORMAL4[remainder][CLASSES4[row % 2][column % 2]]
        threshold = 4
    else:
        scale = NORMAL8[remainder][CLASSES8[row % 4][column % 4]]
        threshold = 6
    if quotient >= threshold:
        value = level * weight * scale * (2 ** (quotient - threshold))
    else:
        divisor = 2 ** (threshold - quotient)
        value = (level * weight * scale + divisor // 2) // divisor
    return (0, value) if -32768 <= value <= 32767 else (1, 0)


def cases():
    rng = Random(8374)
    for size in (4, 8):
        for qp, row, column in product(range(52), range(size), range(size)):
            yield size, False, row, column, qp, rng.randrange(1, 256), rng.randrange(-127, 128)
    for index in range(4096):
        size = rng.choice((4, 8))
        if index % 23 == 0:
            yield 4, True, 0, 0, rng.randrange(52), 0, rng.randrange(-32768, 32768)
        else:
            yield size, index % 11 == 0, rng.randrange(8), rng.randrange(8), rng.randrange(64), rng.randrange(256), rng.randrange(-32768, 32768)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    simulator_options(parser)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="hawkeye-avc-scale-") as temporary:
        root = Path(temporary)
        vectors = root / "scale.hex"
        with vectors.open("w") as output:
            for size, dc, row, column, qp, weight, level in cases():
                error, value = expected(size, dc, row, column, qp, weight, level)
                vector = int(size == 8)
                for operand, bits in ((dc, 1), (row, 3), (column, 3), (qp, 6), (weight, 8),
                                      (level, 16), (error, 1), (value, 16)):
                    vector = (vector << bits) | (operand & ((1 << bits) - 1))
                output.write(f"{vector:014x}\n")
        simulate("avc_uhd_inverse_scale", root, args, f"+VECTORS={vectors}")


if __name__ == "__main__":
    main()
