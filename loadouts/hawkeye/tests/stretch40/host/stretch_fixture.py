#!/usr/bin/env python3
"""Bind the six established high-detail pictures and their independent AV1 oracle."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from paced_payload import APPROVED_FIRMWARE, FIRMWARE, GROUP, approved_group


STRETCH_FPS = 40
STRETCH_PICTURES = 24_000
STRETCH_MAX_CAPTURE_BYTES = 128 * 1024 * 1024
STRETCH_MAGIC = b"HWPTR040"
DETAIL_FIRMWARE = "510e394576fc2456a14706f864a842fc486940082e92d3af55d5d2889dea55a9"
DETAIL_SOURCE_PINS = {
    "reference/manifest.json": "f6a42486e5e4f85f1128594981302dc84e6a20e34bed7002eee7ca2eee788b2b",
    "reference/input.prores": "dd1a25fb0b6a184790b8a29792622b6ef945951e60752e0e02cf67bf90b76ad8",
    "cases.txt": "2d09d69ea2e667669a29b14de4d7141456002e9e5af2eecc8cf5a0db58e2d797",
    "av1-reference/hardware.obu": "6cb6ef15193e82bb60f1d975ace33d157cd09885898b9a16896a44dcbc62b3e0",
    "av1-reference/result.json": "c3899ade2873d41100afff2466f1876e145aabbb46853ae4f274b5abcee164da",
    "av1-reference/libaom-av1.i420": "4ee2c767a7003b4b19e9e88e41bd337b1b47e8a7de354c362df072786fe6dcde",
    "av1-reference/libdav1d.i420": "4ee2c767a7003b4b19e9e88e41bd337b1b47e8a7de354c362df072786fe6dcde",
}


def digest(data):
    return sha256(data).hexdigest()


def packed(assets, expected):
    header = FIRMWARE.pack(b"HWPFX001", *(len(packet) for packet, _ in assets),
                           *(len(oracle) for _, oracle in assets))
    firmware = header + b"".join(data for pair in assets for data in pair)
    if digest(firmware) != expected:
        raise ValueError("six-picture firmware differs from the pinned byte oracle")
    return firmware


def detail_manifest(assets):
    return {
        "schema": 1,
        "persona_id": 1,
        "output_size": [1920, 1080],
        "fixture": "high-detail",
        "frames": [
            {"input_bytes": len(packet), "input_sha256": digest(packet),
             "output_bytes": len(oracle), "output_sha256": digest(oracle),
             "random_access": index % 3 == 0, "keyframe": index % 3 == 0}
            for index, (packet, oracle) in enumerate(assets)
        ],
        "source_sha256": DETAIL_SOURCE_PINS,
        "paced_firmware_sha256": DETAIL_FIRMWARE,
    }


def stage_detail(source, output):
    files = {}
    for relative, expected in DETAIL_SOURCE_PINS.items():
        data = (source / relative).read_bytes()
        if digest(data) != expected:
            raise ValueError(f"changed high-detail source {relative}")
        files[relative] = data
    packets = files["reference/input.prores"]
    oracle = files["av1-reference/hardware.obu"]
    encoder = json.loads(files["av1-reference/result.json"])
    if encoder["frames"] != GROUP or encoder["geometry"] != [1920, 1080]:
        raise ValueError("high-detail encoder receipt has the wrong geometry")
    assets = []
    in_cursor = out_cursor = 0
    for index, line in enumerate(files["cases.txt"].decode().splitlines()):
        label, _, offset, size, _, _, out_size = line.split()
        offset, size, out_size = map(int, (offset, size, out_size))
        if (label != f"camera_{index}" or offset != in_cursor or
                encoder["frame_id_bytes_cycles_to_last_cycles_to_first"][index][:2] != [index, out_size]):
            raise ValueError(f"inconsistent high-detail frame {index}")
        assets.append((packets[offset:offset + size], oracle[out_cursor:out_cursor + out_size]))
        in_cursor += size
        out_cursor += out_size
    if (len(assets) != GROUP or in_cursor != len(packets) or out_cursor != len(oracle) or
            len({data for data, _ in assets}) != GROUP or len({data for _, data in assets}) != GROUP):
        raise ValueError("high-detail fixture must contain six complete and distinct pictures")
    firmware = packed(assets, DETAIL_FIRMWARE)
    output.mkdir(parents=True)
    for index, (packet, encoded) in enumerate(assets):
        (output / f"frame-{index}.prores").write_bytes(packet)
        (output / f"frame-{index}.obu").write_bytes(encoded)
    (output / "manifest.json").write_text(json.dumps(detail_manifest(assets), indent=2) + "\n")
    (output / "prores-av1-high-detail-6.hwp").write_bytes(firmware)


def stretch_group(bundle, fixture):
    if fixture == "held-out":
        manifest, assets = approved_group(bundle)
        packed(assets, APPROVED_FIRMWARE)
        return manifest, assets, APPROVED_FIRMWARE
    assets = [((bundle / f"frame-{index}.prores").read_bytes(),
               (bundle / f"frame-{index}.obu").read_bytes()) for index in range(GROUP)]
    packed(assets, DETAIL_FIRMWARE)
    expected = detail_manifest(assets)
    if json.loads((bundle / "manifest.json").read_text()) != expected:
        raise ValueError("high-detail manifest differs from the pinned assets")
    return expected, assets, DETAIL_FIRMWARE


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    stage_detail(args.source, args.output)
