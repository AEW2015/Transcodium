"""Short public I420 stimulus with motion, chroma, edges and refreshes."""
from pathlib import Path
import sys


def pictures():
    neutral = bytes([128]) * 3133440
    yield neutral
    color = bytearray(neutral)
    for offset, width, scale, value in ((0, 1920, 1, 224), (2088960, 960, 2, 96),
                                         (2611200, 960, 2, 176)):
        for y in range(416//scale, 672//scale):
            start = offset + y*width + 832//scale
            color[start:start+256//scale] = bytes([value]) * (256//scale)
    yield color
    yield neutral
    for level in (8, 24, 48):
        stripe = bytes([128-level])*8 + bytes([128+level])*8
        yield stripe*(120*1080) + neutral[1920*1080:]
    yield neutral
    yield neutral


if __name__ == '__main__':
    with Path(sys.argv[1]).open('xb') as output:
        for picture in pictures():
            output.write(picture)
