#!/usr/bin/env python3
"""Run the directed Bank A AXI read arbiter replay."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import runpy
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
SOURCE_NAMES = ("avc_bank_a_read_arbiter.sv", "bank_a_read_arbiter_tb.sv")
TOP = "bank_a_read_arbiter_tb"


def sha256(path):
    with path.open("rb") as data:
        return file_digest(data, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    packaged_env = runpy.run_path(str(HERE.parents[4] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (args.work / "build.log").open("wb") as log:
        subprocess.run([verilator, "--binary", "--timing", "--Wall", "--build-jobs", "1", "--top-module", TOP,
                        "--Mdir", args.work / "obj", *(HERE / name for name in SOURCE_NAMES)],
                       stdout=log, stderr=subprocess.STDOUT, env=packaged_env(verilator), check=True, timeout=180)
    stdout = subprocess.check_output([args.work / "obj" / f"V{TOP}"], text=True, timeout=20)
    (args.work / "arbiter.log").write_text(stdout)
    line, = [row for row in stdout.splitlines() if row.startswith("AXI_READ_ARB_PASS ")]
    accepted, returned, peak, ar_stalls, r_stalls, reordered, errors, rejected = map(int, line.split()[1:])
    if (accepted, returned, peak, errors, rejected) != (18, 40, 4, 1, 2) or min(ar_stalls, r_stalls, reordered) <= 0:
        raise ValueError("directed AXI coverage differs")
    receipt = {"schema": "hawkeye-bank-a-axi-read-arbiter-v1", "result": "PASS", "hardware_run": False,
               "tested_clients": 3, "configured_read_credits_per_client": 4, "accepted_read_commands": accepted,
               "returned_read_beats": returned, "peak_reserved_credits_per_client": peak,
               "address_stall_cycles": ar_stalls, "response_stall_cycles": r_stalls,
               "accepted_interleaved_burst_beats": reordered, "routed_error_responses": errors, "rejected_unsolicited_ids": rejected,
               "source_sha256": {name: sha256(HERE / name) for name in (*SOURCE_NAMES, Path(__file__).name)}}
    output = args.work / "sony-bank-a-read-arbiter.json"
    output.write_text(json.dumps(receipt, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
