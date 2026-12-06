"""Shared stock decoder and fixed-point scaling helpers."""

import hashlib
import re

FFMPEG = ["ffmpeg", "-nostdin", "-hide_banner", "-xerror"]
START = re.compile(rb"\x00\x00(?:\x00)?\x01")

def digest(data):
    return hashlib.sha256(data).hexdigest()


def scale_nv12(frame, width, height):
    """Match the rounded 2x2 box independently on Y and interleaved U/V."""
    output = bytearray()
    for base, rows, step in ((0, height, 1), (width * height, height // 2, 2)):
        for row in range(0, rows, 2):
            a = base + row * width
            b = a + width
            for col in range(0, width, 2 * step):
                for channel in range(step):
                    i = col + channel
                    output.append((frame[a+i] + frame[a+i+step] +
                                   frame[b+i] + frame[b+i+step] + 2) // 4)
    return output


def plane_hashes(frame, width, height):
    split = width * height
    uv = frame[split:]
    return {"y": digest(frame[:split]), "u": digest(uv[::2]), "v": digest(uv[1::2])}
