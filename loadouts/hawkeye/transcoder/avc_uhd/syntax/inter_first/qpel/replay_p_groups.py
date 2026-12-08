#!/usr/bin/env python3
"""Replay full native P motion partitions through the packed qpel request and arithmetic paths."""

import argparse
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess

from replay_chroma4 import ADDRESSES, BASE, checked_source, fixture_arguments, stock_cases


HERE = Path(__file__).resolve().parent
SHAPES = {"P_Skip": 0, "P_L0_16x16": 0, "P_L0_L0_8x16": 1, "P_L0_L0_16x8": 2, "P_8x8": 3}
SOURCE_FILES = tuple(HERE / name for name in (
    "avc_uhd_inter_p_group_requests.sv", "avc_uhd_qpel_luma4.sv", "avc_uhd_qpel_chroma4.sv",
    "p_group_prediction_tb.sv", "p_group_prediction_tb.cpp"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    fixture_arguments(parser)
    args = parser.parse_args()
    args.work.mkdir(mode=0o700)
    stock, inventory, oracle = checked_source(args)
    stimulus = args.work / "private-native-p-groups.txt"
    blocks = []
    with stimulus.open("x") as stream:
        for address, case in stock_cases(args.work, args.oracle_work / "p-raster-probe.log", stock, inventory,
                                         addresses=sorted((*ADDRESSES, 210))):
            motion = case["motion"]
            shape = SHAPES[case["name"]]
            fields = [16 * (address % 240), 16 * (address // 240), shape, address + 1]
            fields.extend(component for part in motion for component in part[2:])
            print(*fields, b"".join(case["pred"]).hex(), file=stream)
            blocks.append({"macroblock": address, "type": case["name"], "shape": shape})
    del stock
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    environment = run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    obj = args.work / "obj"
    with (args.work / "build.log").open("wb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "-j", "1", "-Wall", "--top-module", "p_group_prediction_tb",
                        "--Mdir", obj, *SOURCE_FILES], env=environment(verilator),
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    line = subprocess.check_output([obj / "Vp_group_prediction_tb", args.reference, stimulus], text=True)
    count, groups, no_gap, stalled = map(int, line.split())
    if (count != len(blocks) or groups != count * 96 or no_gap != groups + 3 or stalled <= no_gap or
            {b["shape"] for b in blocks} != {0, 1, 2, 3}):
        raise ValueError(f"incomplete group, shape or flow-control coverage: {line.strip()}")
    receipt = {
        "scope": "Original Sony P motion groups through packed luma and chroma RTL with preclamped windows supplied by the testbench",
        "hardware_run": False, "source_access_unit": 3, "blocks": blocks, "groups_per_schedule": groups,
        "visible_prediction_samples_per_schedule": groups * 4, "unstalled_cycles": no_gap, "stalled_cycles": stalled,
        "rejected_unaligned_macroblock": True, "original_reference_sha256": BASE.digest(args.reference),
        "stock_vectors_sha256": BASE.digest(stimulus), "stock_oracle": oracle,
        "source_sha256": {path.name: BASE.digest(path) for path in (*SOURCE_FILES, Path(__file__),
                                                                  HERE / "replay_chroma4.py")},
    }
    (args.work / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
