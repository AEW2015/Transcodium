"""Small synthetic cut that fills the original 1024-word cam8 input FIFO."""
from pathlib import Path
import sys


def pictures():
    # One eight-column dark/light pair in every other 16x16 luma block.
    chart = bytearray([128])*3133440
    stripe = bytes([68])*8 + bytes([188])*8
    for y in range(1080):
        phase = (y//16) & 1
        for x in range(phase*16, 1920, 32):
            pos = y*1920 + x
            chart[pos:pos+16] = stripe[::-1] if phase else stripe
    yield chart
    bars = bytearray()
    for width, height, levels in (
        (1920, 1080, [235, 219, 188, 173, 78, 63, 32, 16]),
        (960, 540, [128, 16, 154, 42, 214, 102, 240, 128]),
        (960, 540, [128, 138, 16, 26, 230, 240, 118, 128]),
    ):
        bars.extend(b''.join(bytes([v])*(width//8) for v in levels)*height)
        bars.extend(bytes([128])*(width*(8 if width == 1920 else 4)))
    yield bars


if __name__ == '__main__':
    with Path(sys.argv[1]).open('xb') as dest:
        for picture in pictures():
            dest.write(picture)
