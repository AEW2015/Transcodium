#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Prepare a reproducible Avant-E ProRes 422 Standard and AV1 test fixture."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

BOARD = Path(__file__).resolve().parent
TOOLS = BOARD.parent / "scu200" / "source" / "tests"
sys.path.insert(0, str(TOOLS))

from fixtures import FFMPEG
from prepare_capture import LUMA, prores_nv12
from spatial_hd_model import means_of
from spatial_model import encode


def generate_mov(directory):
    subprocess.run([sys.executable, TOOLS / "make_raster.py"], cwd=directory, check=True)
    output = directory / "synthetic.mov"
    subprocess.run([
        *FFMPEG, "-v", "error", "-xerror", "-f", "rawvideo", "-pixel_format", "nv12",
        "-video_size", "3840x2160", "-framerate", "30", "-i", directory / "input.nv12",
        "-vf", r"select=not(eq(n\,1))", "-frames:v", "2", "-c:v", "prores_ks", "-threads", "1",
        "-filter_threads", "1", "-profile:v", "standard", "-mbs_per_slice", "8",
        "-pix_fmt", "yuv422p10le", output,
    ], check=True)
    return output


def write_uhd(source, output, count):
    command = [*FFMPEG, "-v", "error", "-xerror", "-c:v", "prores", "-i", source,
               "-map", "0:v:0", "-pix_fmt", "yuv422p10le", "-f", "rawvideo", "-"]
    with output.open("xb") as raster, subprocess.Popen(command, stdout=subprocess.PIPE) as decoder:
        for _ in range(count):
            frame = decoder.stdout.read(4 * LUMA)
            if len(frame) != 4 * LUMA:
                raise ValueError("short ProRes picture from the stock decoder")
            raster.write(prores_nv12(frame))
        if decoder.stdout.read(1) or decoder.wait():
            raise ValueError("stock decoder output does not match the fixture count")


def prepare(source, output, include_uhd):
    subprocess.run([sys.executable, TOOLS / "prepare_capture.py", "prores", source, output], check=True)
    (output / "input.bin").rename(output / "input.prores")
    units = json.loads((output / "manifest.json").read_text())["access_units"]
    if any(unit["size"] > 196608 for unit in units):
        raise ValueError("at least one ProRes access unit exceeds the Avant 196,608-byte limit")
    frame_bytes = 1920 * 1080 * 3 // 2
    with (output / "scaled.nv12").open("rb") as raster, (output / "expected.obu").open("xb") as oracle:
        for _ in units:
            frame = raster.read(frame_bytes)
            if len(frame) != frame_bytes:
                raise ValueError("short 1080p oracle picture")
            packet, _ = encode(means_of(frame), 1920, 1080)
            if len(packet) > 16372:
                raise ValueError("AV1 picture exceeds the Avant 16,372-byte response payload")
            oracle.write(packet)
    if include_uhd:
        write_uhd(source, output / "decoded.nv12", len(units))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--mov", type=Path, help="use an existing progressive UHD ProRes Standard MOV")
    parser.add_argument("--include-uhd", action="store_true", help="write the legacy UHD raster oracle")
    args = parser.parse_args()
    with TemporaryDirectory() as temporary:
        source = args.mov.resolve(strict=True) if args.mov else generate_mov(Path(temporary))
        prepare(source, args.output, args.include_uhd)


if __name__ == "__main__":
    main()
