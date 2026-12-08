#!/usr/bin/env python3
"""Write exact native Sony slice rasters through one stalled Bank A write port."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess

from replay_i420_store import FRAME_BYTES, HERE, INPUTS, digest


TOP = "avc_uhd_i420_slice_writers"
SOURCES = (HERE / "avc_uhd_i420_store.sv", HERE / f"{TOP}.sv", HERE / "i420_slice_writers_tb.cpp")
FIRST = (0, 3840, 7920, 12000, 16080, 20160, 24240, 28320)
MANIFEST = "2ee07492490756b5392a6675438feebba10985f27acd6eec36edf3e78784ba5d"


def check_layout(headers, manifest):
    if digest(manifest) != MANIFEST or len(json.loads(manifest.read_text())["packets"]) != 435:
        raise ValueError("expected the original Sony native packet manifest")
    layouts, rows = [], []
    with headers.open() as stream:
        for line in stream:
            if "Packet:" in line and rows:
                layouts.append(tuple(rows))
                rows = []
            if "first_mb_in_slice" in line:
                match = re.search(r"=\s*(\d+)\s*$", line)
                if not match:
                    raise ValueError("invalid source first_mb_in_slice in header trace")
                rows.append(int(match[1]))
    if rows:
        layouts.append(tuple(rows))
    if layouts != [FIRST] * 435:
        raise ValueError("the original clip did not use the expected eight row-aligned VCLs in every picture")


def main():
    parser = ArgumentParser(description=__doc__)
    for name in (*INPUTS, "headers", "manifest", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    for name, expected in INPUTS.items():
        path = getattr(args, name)
        if path.stat().st_size != FRAME_BYTES or digest(path) != expected:
            raise ValueError(f"{name} does not match the accepted native RTL capture")
    check_layout(args.headers, args.manifest)
    work = args.output
    work.mkdir(mode=0o700)
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    env = run_path(str(HERE.parents[2] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "build.log").open("wb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "-j", "1", "-Wall", "-Wno-PINCONNECTEMPTY",
                        "--top-module", TOP, "--Mdir", work / "obj", *SOURCES], env=env(verilator),
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    with (work / "test.log").open("w") as log:
        subprocess.run([work / "obj" / f"V{TOP}", args.native_b, args.native_p], check=True,
                       stdout=log, stderr=subprocess.STDOUT)
    observations = {}
    cases = ("native-b", "one-slice-write-error", "native-p-same-instance-retry")
    for name, line in zip(cases, (work / "test.log").read_text().splitlines(), strict=True):
        label, *fields = line.split()
        cycles, writes, peak, reordered, fourth_slice_writes = map(int, fields)
        expected = FRAME_BYTES // 32
        lane_writes = 17 * 24 * 3840 // 32
        if (label != name or not 0 < peak <= 64 or
                (name == "one-slice-write-error" and not (1 <= fourth_slice_writes <= 8 and
                                                          writes == expected - lane_writes + fourth_slice_writes)) or
                (name != "one-slice-write-error" and (writes != expected or fourth_slice_writes != lane_writes))):
            raise ValueError(f"unexpected write retirement {line}")
        observations[name] = {"cycles": cycles, "aligned_writes": writes, "peak_pending_responses": peak,
                              "responses_reordered_across_slice_ids": reordered, "fourth_slice_writes": fourth_slice_writes}
    result = {"scope": "Original Sony eight-slice writer and shared Bank A AXI write service in RTL simulation",
              "hardware_run": False, "native_capture_sha256": INPUTS, "geometry": [3840, 2160],
              "source_packet_manifest_sha256": MANIFEST, "source_header_trace_sha256": digest(args.headers),
              "original_pictures_with_checked_layout": 435, "native_first_macroblocks": FIRST,
              "same_instance_retry_after_slice_write_fault": True, "unowned_response_quarantined": True,
              "observations": observations,
              "source_sha256": {path.name: digest(path) for path in (*SOURCES, Path(__file__))}}
    (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
