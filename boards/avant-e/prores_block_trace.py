#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Compare the eight coefficient rows and IDCT rows at Boat luma (1168, 648)."""

import argparse
import json
from pathlib import Path
import struct


def load(path):
    data = path.read_bytes()
    if len(data) != 260 or struct.unpack_from("<I", data)[0] != 3:
        raise ValueError(f"Incomplete block trace in {path}")
    levels = [struct.unpack_from("<8h", data, 4 + 16 * row) for row in range(8)]
    pixels = []
    for row in range(8):
        value = int.from_bytes(data[132 + 16 * row:148 + 16 * row], "little")
        pixels.append(tuple(value >> (10 * column) & 1023 for column in range(8)))
    return levels, pixels


def differences(expected, actual):
    return [{"row": row, "column": column, "rtl": expected[row][column], "board": actual[row][column]}
            for row in range(8) for column in range(8) if expected[row][column] != actual[row][column]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rtl", type=Path)
    parser.add_argument("board", type=Path)
    args = parser.parse_args()
    rtl_levels, rtl_pixels = load(args.rtl)
    board_levels, board_pixels = load(args.board)
    print(json.dumps({"coefficient_differences": differences(rtl_levels, board_levels),
                      "pixel_differences": differences(rtl_pixels, board_pixels)}, indent=2))


if __name__ == "__main__":
    main()
