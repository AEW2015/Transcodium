#!/usr/bin/env python3
"""Wrap complete SU65 single-tile Q80 pictures in an IVF file.

Each input is one raw entropy tile, in display order. Only pass frames the
encoder marked successful. Default to all keyframes. For anchor streams,
use the frame type reported by the encoder.
"""
import argparse
from pathlib import Path
import struct


# av1_hd_headers, WIDTH=TILE_SPLIT=1920, HEIGHT=1088, RENDER_HEIGHT=1080.
# Temporal delimiter, sequence header and OBU_FRAME type with explicit size.
PREFIX = bytes.fromhex("1200 0a0b00000042abbfc3f0000020 32")
KEY = bytes.fromhex("120efe086f7fea00000020")
# Anchor inter frames omit the sequence header and leave slot zero intact.
# After seven flag bits, refresh_frame_flags occupies the next eight bits.
# Clear the 0x02 bit in the second byte of the original refreshing inter header.
INTER_PREFIX = bytes.fromhex("1200 32")
INTER = bytes.fromhex("38000000083bf821b82ffd4000000200")


def ivf_header(frames, fps=30):
    if not 0 < fps < 1 << 32 or not 0 <= frames < 1 << 32:
        raise ValueError("Invalid IVF rate or count")
    return struct.pack("<4sHH4sHHIIII", b"DKIF", 0, 32, b"AV01", 1920, 1088,
                       fps, 1, frames, 0)


def frame_header(pts, tile_bytes, reserve=False, *, key=True):
    prefix, payload = (PREFIX, KEY) if key else (INTER_PREFIX, INTER)
    size = len(payload) + tile_bytes
    if tile_bytes <= 0 or size >= 1 << 32:
        raise ValueError("Invalid tile length")
    # Low-overhead AV1 permits a non-minimal LEB128. A live, seekable
    # recording can reserve five bytes up front for any 32-bit OBU size.
    leb = bytearray()
    while size >= 128 or (reserve and len(leb) < 4):
        leb.append(128 | (size & 127))
        size >>= 7
    leb.append(size)
    header = prefix + leb + payload
    if len(header) + tile_bytes >= 1 << 32:
        raise ValueError("Frame too large for IVF")
    return struct.pack("<IQ", len(header) + tile_bytes, pts) + header


def write_frame(out, pts, chunks, tile_bytes=None, *, key=True):
    """Consume one successful tile from an iterable of bytes-like chunks.

    Set key=False only for an inter picture referencing a fixed keyframe.
    Known lengths give byte-identical native packets, even on pipes. With
    unknown length, write at the end of a seekable file. End iteration only
    on success. If the iterator raises, truncate back to the previous frame.
    """
    if tile_bytes is not None:
        out.write(frame_header(pts, tile_bytes, key=key))
        count = sum(out.write(chunk) for chunk in chunks)
        if count != tile_bytes:
            raise ValueError(f"Expected {tile_bytes} bytes for frame {pts}, received {count}")
        return

    start = out.tell()
    out.seek(start + len(frame_header(pts, 1, reserve=True, key=key)))
    try:
        count = sum(out.write(chunk) for chunk in chunks)
        end = out.tell()
        out.seek(start)
        out.write(frame_header(pts, count, reserve=True, key=key))
        out.seek(end)
    except BaseException:
        out.seek(start)
        out.truncate()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New IVF file")
    parser.add_argument("tiles", nargs="+", type=Path)
    parser.add_argument("--fps", type=int, default=30, help="Nominal playback rate")
    parser.add_argument("--anchor", action="store_true",
                        help="Fixed reference with keyframes at 0, 30, 60, ...")
    parser.add_argument("--keys", metavar="0,1,4,...",
                        help="Override cadence with exact zero-based anchor keyframe indices")
    args = parser.parse_args()
    count = len(args.tiles)
    keys = range(0, count, 30 if args.anchor else 1)
    if args.keys is not None:
        try:
            indices = [int(field) for field in args.keys.split(",")]
        except ValueError:
            parser.error("--keys expects comma-separated integer indices")
        if indices[0] != 0 or indices[-1] >= count or indices != sorted(set(indices)):
            parser.error("--keys must start at 0 and increase strictly within the input list")
        keys = set(indices)
    header = ivf_header(count, args.fps)
    with args.output.open("xb") as out:
        try:
            out.write(header)
            for pts, tile in enumerate(args.tiles):
                with tile.open("rb") as src:
                    write_frame(out, pts, iter(lambda: src.read(65536), b""), tile.stat().st_size,
                                key=pts in keys)
        except BaseException:
            args.output.unlink()
            raise


if __name__ == "__main__":
    main()
