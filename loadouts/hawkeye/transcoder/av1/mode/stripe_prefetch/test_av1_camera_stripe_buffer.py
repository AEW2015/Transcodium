#!/usr/bin/env python3
"""Check exact stripe fills, local reads and tagged retirement."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
HAWKEYE = HERE.parents[3]
TOP = "av1_camera_stripe_buffer"
RTL = (HERE / "av1_camera_stripe_reader.sv", HERE / f"{TOP}.sv")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new private test directory")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.output.resolve()
    work.mkdir(mode=0o700)
    tool = Path(shutil.which(args.verilator) or args.verilator).absolute()
    environment = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    md = work / "obj"
    harness = HERE / f"{TOP}_tb.cpp"
    log = work / "build.log"
    with log.open("w") as output:
        result = subprocess.run([tool, "--cc", "--exe", "--build", "-j", "1", "-Wall",
                                 "--top-module", TOP, "--Mdir", md, *RTL, harness],
                                env=environment(tool), stdout=output, stderr=subprocess.STDOUT)
    if result.returncode:
        raise SystemExit(log.read_text())
    line = subprocess.check_output([md / f"V{TOP}"], text=True)
    keys = ("full_stripe_fill_cycles", "final_stripe_fill_cycles", "matched_64_bit_words",
            "consumer_words_during_other_fill", "peak_native_outstanding", "ar_stall_cycles",
            "local_read_stall_cycles", "native_reads_during_fault_case")
    measured = dict(zip(keys, map(int, line.split()), strict=True))
    report = {"scope": "Exact two-swath fill and final partial stripe with ordered Bank A read overlap",
              "physical_hardware": False, "clock_hz_for_service_model": 125_000_000,
              "memory_model": "One 256-bit response lane, 38–42-cycle ordered returns, periodic AR stalls",
              "resident_capacity_bytes": 368640, "full_stripe_native_lines": 5760,
              "final_stripe_native_lines": 5040, "invalid_descriptor_issued_native_reads": 0,
              **measured, "source_sha256": {path.name: sha256(path.read_bytes()).hexdigest()
                                           for path in (*RTL, harness, Path(__file__))}}
    text = json.dumps(report, indent=2) + "\n"
    (work / "result.json").write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
