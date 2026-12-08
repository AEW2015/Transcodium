#!/usr/bin/env python3
"""Check H.264 POC type 0 against Sony slice headers and container timestamps."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from test_display_order import SONY_SHA256, simulate, simulator_options


def field(packet, key):
    return [int(value) for value in re.findall(rf"\s{key}\s+[01]+ = (-?\d+)", packet)]


def camera_vectors(clip, manifest, ffmpeg):
    inventory = json.loads(manifest.read_text())
    source = inventory["packets"]
    with clip.open("rb") as input_file:
        checksum = file_digest(input_file, "sha256").hexdigest()
    if inventory["source_sha256"] != checksum or checksum != SONY_SHA256 or len(source) != 435:
        raise ValueError("input and packet inventory must match the original Sony clip")

    trace = subprocess.run([
        ffmpeg, "-nostdin", "-v", "info", "-nostats", "-copyts", "-i", clip, "-map", "0:v:0",
        "-c:v", "copy", "-bsf:v", "trace_headers", "-f", "null", "-",
    ], check=True, capture_output=True, text=True).stderr
    packets = re.split(r"Packet: (\d+) bytes", trace)[1:]
    if len(packets) != 2 * len(source) or any(field(trace, key) for key in (
            "memory_management_control_operation", "delta_pic_order_cnt_bottom")):
        raise ValueError("trace differs from the Sony progressive POC type 0 workload")
    if (set(field(trace, "pic_order_cnt_type")) != {0} or
            set(field(trace, "log2_max_pic_order_cnt_lsb_minus4")) != {1} or
            set(field(trace, "frame_mbs_only_flag")) != {1}):
        raise ValueError("unexpected picture-order syntax")

    expected = []
    group_start = 0
    for index, frame in enumerate(source):
        size, packet = packets[index * 2:index * 2 + 2]
        timing = re.search(r"pts (-?\d+), dts (-?\d+), duration (\d+)", packet)
        if not timing or (int(size), *map(int, timing.groups())) != (
                frame["avcc_bytes"], frame["pts"], frame["dts"], frame["duration"]):
            raise ValueError(f"packet timing or length differs at {index}")
        nal = field(packet, "nal_unit_type")
        ref = field(packet, "nal_ref_idc")
        slices = [(kind, priority != 0) for kind, priority in zip(nal, ref, strict=True) if kind in (1, 5)]
        lsb = field(packet, "pic_order_cnt_lsb")
        if len(slices) != 8 or len(set(slices)) != 1 or len(lsb) != 8 or len(set(lsb)) != 1:
            raise ValueError(f"disagreeing slice order fields at {index}")
        kind, is_reference = slices[0]
        idr = kind == 5
        if idr != frame["idr"]:
            raise ValueError(f"random access metadata differs at {index}")
        if idr:
            group_start = frame["display_index"]
        expected.append((idr, is_reference, lsb[0], 0, frame["display_index"] - group_start))
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip", type=Path)
    parser.add_argument("sony_packet_manifest", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    simulator_options(parser)
    args = parser.parse_args()

    directed = [(0, 0, 1, 1, 0), (1, 0, 0, 1, 0), (1, 1, 0, 0, 0), (0, 1, 16, 0, 16),
                (0, 1, 0, 0, 32), (0, 0, 31, 0, 31), (0, 0, 15, 0, 47), (0, 1, 25, 0, 25)]
    camera = camera_vectors(args.clip, args.sony_packet_manifest, args.ffmpeg)
    with TemporaryDirectory(prefix="hawkeye-avc-poc-") as temporary:
        root = Path(temporary)
        vectors = root / "poc.hex"
        with vectors.open("w") as output:
            for idr, ref, lsb, error, poc in [*directed, *camera]:
                control = (idr << 7) | (ref << 6) | (lsb << 1) | error
                output.write(f"{control:02x}{poc & 0xFFFFFFFF:08x}\n")
        simulate("avc_uhd_poc_type0", root, args, f"+VECTORS={vectors}")


if __name__ == "__main__":
    main()
