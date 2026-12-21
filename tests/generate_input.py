#!/usr/bin/env python3
"""Generate one synthetic 1920x1080 I420 frame in LPC7 DMA tile order."""
import argparse
from pathlib import Path


def generate():
    # Luma and chroma have slow ramps, with neutral samples below the picture.
    luma = [
        bytes(32 + (x // 8 + y // 8) % 160 for x in range(1920)) if y < 1080
        else bytes([128]) * 1920
        for y in range(1088)
    ]
    chroma = [
        [
            bytes(104 + (x // 16 + y // 16 + plane * 13) % 48 for x in range(960))
            if y < 540 else bytes([128]) * 960
            for y in range(544)
        ]
        for plane in (1, 2)
    ]
    planes = (luma, *chroma)
    tiled = bytearray()
    for sy in range(17):
        for sx in range(30):
            for sub in range(16):
                # Morton-ordered 16x16 luma blocks within each 64x64 superblock.
                bx = 4*sx + ((sub >> 1) & 2) + (sub & 1)
                by = 4*sy + ((sub >> 2) & 2) + ((sub >> 1) & 1)
                for plane, side in zip(planes, (16, 8, 8)):
                    x, y = bx*side, by*side
                    for row in plane[y:y+side]:
                        tiled.extend(row[x:x+side])
    assert len(tiled) == 3_133_440
    return tiled


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_bytes(generate())


if __name__ == "__main__":
    main()
