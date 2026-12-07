#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Prepare a reproducible Avant-E ProRes 422 Standard and AV1 test fixture."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

BOARD = Path(__file__).resolve().parent
TOOLS = BOARD.parent / "scu200" / "source" / "tests"
sys.path.insert(0, str(TOOLS))

from fixtures import FFMPEG
from prepare_capture import HEIGHT, LUMA, WIDTH, prores_nv12
from natural import MAX_INPUT_BYTES, RESPONSE_BYTES, FOOTER
from quality import FRAME_BYTES, digest
from quality_camera_fixture import checked_planes
from spatial_hd_model import means_of
from spatial_model import encode
from stream_replay import MAX_PICTURE


def generate_mov(directory, *, chunked=False):
    subprocess.run([sys.executable, TOOLS / "make_raster.py"], cwd=directory, check=True)
    if chunked:
        # Alternating 64x64 UHD blocks force the restricted 1080p AV1
        # encoder's output past one XFR1 reply window.
        luma = [(bytes([a]) * 64 + bytes([b]) * 64) * (WIDTH // 128) for a, b in [(16, 235), (235, 16)]]
        chroma = [(bytes([a]) * 64 + bytes([b]) * 64) * (WIDTH // 128) for a, b in [(16, 240), (240, 16)]]
        with (directory / "input.nv12").open("ab") as raw:
            for row in range(HEIGHT):
                raw.write(luma[row // 64 % 2])
            for row in range(HEIGHT // 2):
                raw.write(chroma[row // 32 % 2])
    output = directory / "synthetic.mov"
    video_filter = r"select=not(eq(n\,1))"
    if chunked:
        video_filter += ",setpts=N/(30*TB)"
    subprocess.run([
        *FFMPEG, "-v", "error", "-xerror", "-f", "rawvideo", "-pixel_format", "nv12",
        "-video_size", "3840x2160", "-framerate", "30", "-i", directory / "input.nv12",
        "-vf", video_filter, "-frames:v", "3" if chunked else "2",
        "-c:v", "prores_ks", "-threads", "1",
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


def write_oracle(raster_path, oracle_path, units, output_limit):
    with raster_path.open("rb") as raster, oracle_path.open("xb") as oracle:
        for unit in units:
            frame = raster.read(FRAME_BYTES)
            checked_planes(frame, unit["scaled"])
            packet, _ = encode(means_of(frame), 1920, 1080)
            if len(packet) > output_limit:
                raise ValueError(f"AV1 picture exceeds the Avant {output_limit:,}-byte output limit")
            oracle.write(packet)
        if raster.read(1):
            raise ValueError("Unlisted 1080p oracle data")


def prepare(source, output, include_uhd, *, chunked=False):
    input_limit = MAX_PICTURE if chunked else MAX_INPUT_BYTES
    output_limit = MAX_PICTURE if chunked else RESPONSE_BYTES - FOOTER.size
    subprocess.run([sys.executable, TOOLS / "prepare_capture.py", "prores", source, output,
                    "--prores-packet-limit", str(input_limit)], check=True)
    (output / "input.bin").rename(output / "input.prores")
    units = json.loads((output / "manifest.json").read_text())["access_units"]
    write_oracle(output / "scaled.nv12", output / "expected.obu", units, output_limit)
    if include_uhd:
        write_uhd(source, output / "decoded.nv12", len(units))


def prepare_camera_fixture(source, output):
    manifest_path = source / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    input_path = source / "input.prores"
    if manifest["input_codec"] != "prores" or digest(input_path) != manifest["input_sha256"]:
        raise ValueError("ProRes fixture hash mismatch")
    units = manifest["access_units"]
    offset = 0
    for unit in units:
        if unit["offset"] != offset or not 0 < unit["size"] <= MAX_PICTURE:
            raise ValueError("Invalid AV11 ProRes packet boundary")
        offset += unit["size"]
    if not units or input_path.stat().st_size != offset:
        raise ValueError("Incomplete AV11 ProRes fixture")
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(prefix="avant-av11-", dir=output.parent) as temporary:
        fixture = Path(temporary) / "fixture"
        fixture.mkdir()
        write_oracle(source / "scaled.nv12", fixture / "expected.obu", units, MAX_PICTURE)
        shutil.copyfile(input_path, fixture / "input.prores")
        shutil.copyfile(manifest_path, fixture / "manifest.json")
        fixture.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    source_arg = parser.add_mutually_exclusive_group()
    source_arg.add_argument("--mov", type=Path, help="use an existing progressive UHD ProRes Standard MOV")
    source_arg.add_argument("--camera-fixture", type=Path, help="reuse a hash-checked frozen chunked camera fixture")
    parser.add_argument("--include-uhd", action="store_true", help="write the legacy UHD raster oracle")
    parser.add_argument("--chunked", action="store_true", help="prepare fixtures for the XFR1 AV1 profile")
    args = parser.parse_args()
    if args.camera_fixture:
        if not args.chunked or args.include_uhd:
            parser.error("--camera-fixture requires --chunked and supplies only the AV1 oracle")
        prepare_camera_fixture(args.camera_fixture, args.output)
        return
    with TemporaryDirectory() as temporary:
        source = args.mov.resolve(strict=True) if args.mov else generate_mov(Path(temporary), chunked=args.chunked)
        prepare(source, args.output, args.include_uhd, chunked=args.chunked)


if __name__ == "__main__":
    main()
