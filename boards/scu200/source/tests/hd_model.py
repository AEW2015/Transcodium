"""Proof of 1080p partial bottom-block syntax for the restricted AV1 encoder."""

import argparse
from pathlib import Path
import random

from grid_model import encode

WIDTH = 1920
HEIGHT = 1080
COLUMNS = WIDTH // 64
ROWS = (HEIGHT + 63) // 64


def flatten(colors):
    return b"".join(
        b"".join(
            b"".join(bytes([colors[y*COLUMNS + x][p]]) * (64 >> chroma) for x in range(COLUMNS))
            * min(64 >> chroma, (HEIGHT >> chroma) - y * (64 >> chroma))
            for y in range(ROWS)
        )
        for p, chroma in enumerate((0, 1, 1))
    )


def main(path, force_last=False):
    rng = random.Random(89463)
    first = [[rng.randrange(16, 240) for _ in range(3)] for _ in range(ROWS * COLUMNS)]
    second = [[v + (j + p) % 15 - 7 for p, v in enumerate(block)] for j, block in enumerate(first)]
    third = [[v + (j % 2) for v in block] for j, block in enumerate(second)]
    test = [first, second, third]
    path.mkdir(parents=True, exist_ok=True)
    with (path/"oracle.obu").open("wb") as out, (path/"oracle.yuv").open("wb") as yuv, \
         (path/"input.nv12").open("wb") as raw, (path/"means.bin").open("wb") as reconstruction:
        previous = None
        for frame_number, frame in enumerate(test):
            predictor = None if force_last and frame_number == len(test) - 1 else previous
            packet, colors, inter = encode(frame, predictor, WIDTH, HEIGHT)
            out.write(packet)
            yuv.write(flatten(colors))
            planar = flatten(frame)
            luma = WIDTH * HEIGHT
            uv = bytearray(luma // 2)
            uv[0::2] = planar[luma:luma + luma//4]
            uv[1::2] = planar[luma + luma//4:]
            raw.write(planar[:luma] + uv)
            reconstruction.write(bytes(sum(colors, [])))
            print(f"1080P_MODEL_FRAME frame={frame_number} inter={int(inter)} bytes={len(packet)}")
            previous = colors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--force-last", action="store_true")
    args = parser.parse_args()
    main(args.directory, args.force_last)
