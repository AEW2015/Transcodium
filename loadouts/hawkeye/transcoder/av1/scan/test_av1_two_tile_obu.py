#!/usr/bin/env python3
"""Verify the bounded two-tile frame OBU assembler against software captures."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import struct
import subprocess
from tempfile import TemporaryDirectory

from replay_lossy_range import obus


ENTROPY = Path(__file__).resolve().parent.parent / "entropy"
TOP = "av1_two_tile_obu"


def software_lengths(value):
    encoded = bytearray()
    while value >= 128:
        encoded.append((value % 128) + 128)
        value //= 128
    encoded.append(value)
    return bytes(encoded)


def scripted_frames():
    rng = Random(9387)
    # OBU lengths on both sides of each LEB128 boundary and at the packet limit.
    for sizes in ((1, 1, 1), (1, 62, 62), (1, 62, 63), (1, 8190, 8190), (1, 8190, 8191), (1, 32768, 32761)):
        prefix, tile0, tile1 = [rng.randbytes(size) for size in sizes]
        suffix = (len(tile0) - 1).to_bytes(2, "little") + tile0 + tile1
        original = b"\x32" + software_lengths(len(prefix) + len(suffix)) + prefix + suffix
        yield (prefix, tile0, tile1), original


def original_frames(replay):
    picture = 0
    for kind, header, payload in obus((replay / "rtl.obu").read_bytes()):
        if kind != 6:
            continue
        tile0 = (replay / f"tile-{2 * picture}.bin").read_bytes()
        tile1 = (replay / f"tile-{2 * picture + 1}.bin").read_bytes()
        suffix = (len(tile0) - 1).to_bytes(2, "little") + tile0 + tile1
        if header[0] != 0x32 or not payload.endswith(suffix):
            raise ValueError("capture differs from the expected two-tile low-overhead profile")
        picture += 1
        yield (payload[:-len(suffix)], tile0, tile1), header + payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--range-replay", type=Path, help="existing two-tile replay from replay_lossy_range.py")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    directed = list(scripted_frames())
    originals = list(original_frames(args.range_replay)) if args.range_replay else []
    if args.range_replay and not originals:
        parser.error("range replay is missing its original-camera frame OBUs")
    frames = directed + originals
    with TemporaryDirectory(prefix="hawkeye-av1-obu-assembler-") as directory:
        work = Path(directory)
        fixture, captured = work / "fixture.bin", work / "assembled.obu"
        with fixture.open("wb") as stream:
            for regions, _ in frames:
                stream.write(struct.pack("<BHH", *(len(region) for region in regions)))
                stream.write(b"".join(regions))
        subprocess.run([args.verilator, "--cc", "--exe", "--build", "-j", "2", "-Wall", "--top-module", TOP,
                        "--Mdir", work / "obj", ENTROPY / f"{TOP}.sv", ENTROPY / f"{TOP}_tb.cpp"],
                       stdout=subprocess.DEVNULL, check=True)
        completed = int(subprocess.check_output([work / "obj" / f"V{TOP}", fixture, captured], text=True))
        expected = b"".join(original for _, original in frames)
        if completed != len(frames) or captured.read_bytes() != expected:
            raise ValueError("assembled bytes differ from the original frame OBUs")
    print(json.dumps({"directed_size_cases": len(directed), "original_camera_frame_obus": len(originals),
                      "malformed_input_tests": 5, "exact_bytes": len(expected), "sha256": sha256(expected).hexdigest()}, indent=2))


if __name__ == "__main__":
    main()
