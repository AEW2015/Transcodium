"""Encode one generated ProRes 422 picture and decode its pixels with stock FFmpeg."""

from pathlib import Path
import struct
import subprocess

from fixtures import FFMPEG

WIDTH, HEIGHT = 144, 64
planes = (
    (64 + (x * 5 + row * 7) % 877 for row in range(HEIGHT) for x in range(WIDTH)),
    (176 + (row % 2) * 320 + (x * 5) % 224 for row in range(HEIGHT) for x in range(WIDTH // 2)),
    (208 + ((row + 1) % 2) * 320 + (x * 3) % 208 for row in range(HEIGHT) for x in range(WIDTH // 2)),
)
Path("prores-source.yuv").write_bytes(b"".join(struct.pack("<H", x) for plane in planes for x in plane))
subprocess.run(FFMPEG + [
    "-v", "error", "-y", "-f", "rawvideo", "-pixel_format", "yuv422p10le",
    "-video_size", f"{WIDTH}x{HEIGHT}", "-i", "prores-source.yuv",
    "-frames:v", "1", "-c:v", "prores_ks", "-threads", "1",
    "-profile:v", "standard", "-mbs_per_slice", "8", "prores.mov",
], check=True)
subprocess.run(FFMPEG + [
    "-v", "error", "-y", "-i", "prores.mov", "-map", "0:v:0",
    "-c:v", "copy", "-f", "data", "prores.icpf",
], check=True)
subprocess.run(FFMPEG + [
    "-v", "error", "-y", "-c:v", "prores", "-i", "prores.mov",
    "-pix_fmt", "yuv422p10le", "-f", "rawvideo", "prores.yuv422p10le",
], check=True)
