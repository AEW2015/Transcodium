#!/usr/bin/env python3
"""Rebuild a two-tile, all-key diagnostic with bytes from the HawkEye range writer."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess


HERE = Path(__file__).resolve().parent
TARGET = HERE.parents[2] / "quartus/prores-hevc-1080p/pcm-rtl/av1_tile_range_writer.sv"
FRAME_SIZE = 1920 * 1080 * 3 // 2
TILE_CAPACITY = 32768
PROFILE = ("--codec=av1", "--obu", "--usage=2", "--cpu-used=6", "--threads=1", "--passes=1", "--lag-in-frames=0",
           "--kf-max-dist=0", "--sb-size=64", "--tile-columns=1", "--min-partition-size=32", "--max-partition-size=32",
           "--enable-tx-size-search=0", "--use-intra-dct-only=1", "--enable-palette=0", "--enable-intrabc=0",
           "--end-usage=q", "--cq-level=28", "--width=1920", "--height=1080", "--fps=30000/1001", "--input-bit-depth=8", "--i420")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def obus(data):
    end = 0
    while end < len(data):
        start = end
        header = data[start]
        if header & 0x81 or not header & 2:
            raise ValueError("expected sized low-overhead AV1 OBUs")
        cursor = start + (2 if header & 4 else 1)
        size = 0
        for shift in range(0, 56, 7):
            if cursor >= len(data):
                raise ValueError("truncated OBU size")
            octet = data[cursor]
            cursor += 1
            size |= (octet & 127) << shift
            if octet < 128:
                break
        else:
            raise ValueError("invalid OBU size")
        end = cursor + size
        if end > len(data):
            raise ValueError("truncated OBU payload")
        yield (header >> 3) & 15, data[start:cursor], data[cursor:end]


def substitute_tiles(reference, candidate, work, pictures):
    frames = 0
    with candidate.open("wb") as output:
        for kind, header, payload in obus(reference.read_bytes()):
            output.write(header)
            if kind != 6:
                output.write(payload)
                continue
            tiles = [(work / f"tile-{2*frames + index}.bin").read_bytes() for index in range(2)]
            length = len(tiles[0]) - 1
            for width in (1, 2, 3, 4):
                if length < 1 << (8 * width):
                    tile_payload = length.to_bytes(width, "little") + b"".join(tiles)
                    if payload.endswith(tile_payload):
                        break
            else:
                raise ValueError(f"frame {frames} tile sizes or range bytes differ from the software reference")
            output.write(payload[:-len(tile_payload)])
            output.write(tile_payload)
            frames += 1
    if frames != pictures:
        raise ValueError(f"expected {pictures} frame OBUs and received {frames}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path, help="matching 1920×1080 FPGA scaler capture as planar I420")
    parser.add_argument("output", type=Path, help="new private output directory")
    parser.add_argument("--aomenc", required=True, type=Path, help="instrumented libaom 3.8.2 aomenc")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--pictures", type=int, default=6)
    args = parser.parse_args()
    reference = args.reference.resolve()
    size = reference.stat().st_size
    if args.pictures <= 0 or size % FRAME_SIZE or size < args.pictures * FRAME_SIZE:
        parser.error("reference must have the requested number of complete 1080p I420 pictures")
    work = args.output.resolve()
    work.mkdir()
    software, candidate, trace = work / "software.obu", work / "rtl.obu", work / "tokens.txt"
    with (work / "encoder.log").open("w") as log:
        subprocess.run([args.aomenc.resolve(), *PROFILE, f"--limit={args.pictures}", "-o", software, reference],
                       env={**os.environ, "A5_TOKEN_TRACE": str(trace)}, stdout=log, stderr=log, check=True)
    if not trace.is_file() or not trace.stat().st_size:
        raise ValueError("instrumented aomenc did not emit the range token trace")
    with (work / "verilator.log").open("w") as log:
        subprocess.run([args.verilator, "--cc", "--exe", "--build", "-j", "2", "--Mdir", work / "obj",
                        "--top-module", "av1_tile_range_writer", f"-GCAPACITY={TILE_CAPACITY}", TARGET,
                        HERE / "av1_range_trace_tb.cpp"], stdout=log, stderr=log, check=True)
    logged = subprocess.check_output([work / "obj/Vav1_tile_range_writer", trace, work / "tile-"], text=True)
    rows = [dict(zip(("tile", "symbols", "bytes", "cycles"), map(int, row.split()), strict=True)) for row in logged.splitlines()]
    if len(rows) != 2 * args.pictures or [row["tile"] for row in rows] != list(range(len(rows))):
        raise ValueError("range trace must contain two tiles per picture")
    substitute_tiles(software, candidate, work, args.pictures)
    sha = digest(candidate)
    if sha != digest(software):
        raise ValueError("AV1 stream rebuilt from RTL tile bytes differs from libaom")
    report = {"pictures": args.pictures, "tile_capacity_bytes": TILE_CAPACITY, "cq_level": 28, "gop_frames": 1,
              "dimensions": [1920, 1080], "capture_sha256": sha, "writer_rtl_sha256": digest(TARGET),
              "reference_encoder_sha256": digest(args.aomenc.resolve()), "tiles": rows}
    (work / "range.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
