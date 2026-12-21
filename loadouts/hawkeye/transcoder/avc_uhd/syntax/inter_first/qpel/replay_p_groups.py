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
COMMON_RTL = ("avc_uhd_inter_p_group_requests.sv", "avc_uhd_qpel_luma4.sv", "avc_uhd_qpel_chroma4.sv")


def score_memory(trace, groups, maximum):
    result = {}
    descriptions = {"A": "native_one_cycle_memory", "B": "native_stalled_memory", "F": "reference_error",
                    "R": "retry_after_error", "I": "replay_after_invalidation"}
    for line in trace.splitlines():
        name, *values = line.split()
        count, cycles, luma, cb, cr, peak = map(int, values)
        if not 1 <= peak <= maximum:
            raise ValueError("reference read credit limit changed")
        result[descriptions[name]] = {"groups": count, "cycles": cycles, "luma_beats": luma,
                                      "cb_beats": cb, "cr_beats": cr, "payload_bytes": (luma + cb + cr) * 32,
                                      "peak_pending_beats": peak}
    one, stalled, fault, retry, invalidated = (result[label] for label in descriptions.values())
    if (one["groups"] != groups or stalled["groups"] != groups or one["cycles"] >= stalled["cycles"] or
            any(one[key] != stalled[key] for key in ("luma_beats", "cb_beats", "cr_beats")) or
            fault["groups"] != 1 or not 1 <= fault["luma_beats"] <= maximum or
            fault["peak_pending_beats"] < min(maximum, 4) or
            fault["cb_beats"] != 0 or fault["cr_beats"] != 0 or retry["groups"] != 96 or
            invalidated["groups"] != 96 or retry["payload_bytes"] != invalidated["payload_bytes"]):
        raise ValueError("native reference, fault or invalidate replay differs")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    fixture_arguments(parser)
    parser.add_argument("--memory-beats", action="store_true", help="use the aligned reference port and caches")
    parser.add_argument("--selective-taps", action="store_true", help="fetch only the taps used by each phase")
    parser.add_argument("--outstanding", type=int, choices=(1, 2, 4, 8), default=1,
                        help="limit outstanding aligned requests in the ordered port")
    args = parser.parse_args()
    if (args.selective_taps or args.outstanding != 1) and not args.memory_beats:
        parser.error("selective taps and multiple outstanding reads require --memory-beats")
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
    if args.memory_beats:
        top = "avc_uhd_inter_p_packed_predict"
        sources = (*COMMON_RTL, f"{top}.sv", "avc_uhd_qpel_reference_window.sv", "p_packed_prediction_tb.cpp")
    else:
        top = "p_group_prediction_tb"
        sources = (*COMMON_RTL, f"{top}.sv", "p_group_prediction_tb.cpp")
    files = tuple(HERE / name for name in sources)
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    environment = run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    obj = args.work / "obj"
    options = ["-GSELECTIVE_TAPS=1'b1"] if args.selective_taps else []
    if args.outstanding != 1:
        options.append(f"-GMAX_OUTSTANDING={args.outstanding}")
    with (args.work / "build.log").open("wb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "-j", "1", "-Wall", "--top-module", top,
                        "--Mdir", obj, *options, *files], env=environment(verilator),
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    trace = subprocess.check_output([obj / f"V{top}", args.reference, stimulus], text=True)
    groups = len(blocks) * 96
    receipt = {
        "hardware_run": False, "source_access_unit": 3, "blocks": blocks, "groups_per_schedule": groups,
        "visible_prediction_samples_per_schedule": groups * 4, "original_reference_sha256": BASE.digest(args.reference),
        "stock_vectors_sha256": BASE.digest(stimulus), "stock_oracle": oracle,
        "source_sha256": {path.name: BASE.digest(path) for path in (*files, Path(__file__),
                                                                  HERE / "replay_chroma4.py", HERE / "p_group_fixture.hpp")},
    }
    if {b["shape"] for b in blocks} != {0, 1, 2, 3}:
        raise ValueError("incomplete native P partition coverage")
    if args.memory_beats:
        receipt["scope"] = "Original Sony P prediction from cached, aligned 32-byte luma and chroma reference beats"
        receipt["phase_selective_taps"] = args.selective_taps
        receipt["maximum_outstanding_beats"] = args.outstanding
        receipt["memory_read_replay"] = score_memory(trace, groups, args.outstanding)
    else:
        count, actual, no_gap, stalled = map(int, trace.split())
        if count != len(blocks) or actual != groups or no_gap != groups + 3 or stalled <= no_gap:
            raise ValueError(f"incomplete group or flow-control coverage: {trace.strip()}")
        receipt.update(scope="Original Sony P motion groups through packed luma and chroma RTL with preclamped windows",
                       unstalled_cycles=no_gap, stalled_cycles=stalled, rejected_unaligned_macroblock=True)
    (args.work / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
