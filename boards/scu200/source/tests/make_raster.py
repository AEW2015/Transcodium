"""Generate a small, deterministic UHD test playlist and its 2:1 scale oracle."""

from pathlib import Path

from fixtures import scale_nv12

WIDTH, HEIGHT = 3840, 2160

with Path("input.nv12").open("wb") as source, Path("scaled.nv12").open("wb") as golden:
    for index in range(3):
        low, high = [(48, 62), (50, 64), (170, 154)][index]
        row = bytes([low]) * (WIDTH // 2) + bytes([high]) * (WIDTH // 2)
        chroma = bytes([108 + index, 143]) * (WIDTH * HEIGHT // 4)
        raster = row * HEIGHT + chroma
        source.write(raster)
        golden.write(scale_nv12(raster, WIDTH, HEIGHT))
