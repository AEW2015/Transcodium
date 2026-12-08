#!/usr/bin/env python3
"""Reproduce the progressive I16 luma significance and coefficient tests."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
RTL = HERE / "avc_cabac_i16_dc_map.sv"
TESTBENCH = HERE / "i16_dc_map_tb.cpp"
EXPECTED = HERE / "i16-dc-map.json"
AC_RTL = HERE / "avc_cabac_i16_ac_map.sv"
AC_EXPECTED = HERE / "i16-ac-map.json"
RESULT = re.compile(r"AVC_I16_(DC|AC)_MAP_PASS masks=(\d+) cbf_cases=(\d+) errors=(\d+) compared_bins=(\d+) stalls=(\d+)\n")
LEVEL_RTL = HERE / "avc_cabac_i16_dc_level.sv"
LEVEL_TESTBENCH = HERE / "i16_dc_level_tb.cpp"
LEVEL_EXPECTED = HERE / "i16-dc-level.json"
LEVEL_RESULT = re.compile(r"AVC_I16_DC_LEVEL_PASS signed_cases=(\d+) count_pairs=(\d+) faults=(\d+) "
                          r"overflow_syntax_cases=(\d+) invalid_counts=(\d+) compared_bins=(\d+) stalls=(\d+)\n")


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def build(work, verilator, rtl, bench, support=(), compiler_flags=()):
    work.mkdir(parents=True)
    hawkeye = HERE.parents[2]
    tools = runpy.run_path(str(hawkeye / "tests/hevc-native-replay/replay.py"))
    environment = tools["verilator_environment"](verilator)
    obj = work / "obj"
    with (work / "build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-j", "2", "--Mdir", obj,
                        "--top-module", rtl.stem, *compiler_flags, *support, rtl, bench], env=environment,
                       stdout=output, stderr=subprocess.STDOUT, check=True, timeout=180)
    return obj / f"V{rtl.stem}"


def run(work, verilator, ac=False):
    rtl = AC_RTL if ac else RTL
    binary = (build(work, verilator, rtl, TESTBENCH, (RTL,), ("-CFLAGS", "-DI16_AC_TEST")) if ac
              else build(work, verilator, rtl, TESTBENCH))
    category = "AC" if ac else "DC"
    coefficients = 15 if ac else 16
    observations = []
    for stalls in (0, 3):
        transcript = subprocess.check_output([binary, str(stalls)], text=True, timeout=60)
        values = RESULT.fullmatch(transcript)
        if values is None:
            raise ValueError("simulation did not report complete significance and coded-block coverage")
        (work / f"stalls-{stalls}.log").write_text(transcript)
        kind, *counts = values.groups()
        masks, cbf_cases, faults, bins, stall_count = map(int, counts)
        if kind != category or (masks, cbf_cases, faults, stall_count) != (1 << coefficients, 512, 2 * coefficients - 1, stalls):
            raise ValueError("simulation coverage differs from the exhaustive fixture")
        observations.append({"coefficient_masks": masks, "neighbour_cbf_cases": cbf_cases,
                             "cabac_reply_error_positions": faults, "regular_bins_compared": bins,
                             "max_stall_cycles": stall_count, "reset_while_waiting_for_bin": True})
    result = {"scope": f"Progressive Intra_16x16 luma {category} category {int(ac)} significance and coded-block RTL simulation",
              "rtl_sha256": digest(rtl), "testbench_sha256": digest(TESTBENCH), "physical_hardware": False,
              "observations": observations}
    if ac:
        result["shared_map_sha256"] = digest(RTL)
    return result


def run_level(work, verilator):
    binary = build(work, verilator, LEVEL_RTL, LEVEL_TESTBENCH)
    observations = []
    for stalls in (0, 3):
        transcript = subprocess.check_output([binary, str(stalls)], text=True, timeout=60)
        values = LEVEL_RESULT.fullmatch(transcript)
        if values is None:
            raise ValueError("simulation did not report complete signed-level coverage")
        (work / f"stalls-{stalls}.log").write_text(transcript)
        magnitudes, counts, faults, overflow, malformed, bins, stall_count = map(int, values.groups())
        if (magnitudes, counts, faults, overflow, malformed, stall_count) != (65536, 136, 44, 4, 2, stalls):
            raise ValueError("simulation coverage differs from the level fixture")
        observations.append({"signed_level_cases": magnitudes, "context_count_pairs": counts,
                             "cabac_reply_error_positions": faults, "escape_overflows": overflow,
                             "invalid_count_cases": malformed, "regular_and_bypass_bins_compared": bins,
                             "max_stall_cycles": stall_count})
    return {"scope": "Progressive Intra_16x16 luma DC category 0 single signed-level RTL simulation",
            "rtl_sha256": digest(LEVEL_RTL), "testbench_sha256": digest(LEVEL_TESTBENCH),
            "physical_hardware": False, "observations": observations}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--verilator", default="verilator")
    case = parser.add_mutually_exclusive_group()
    case.add_argument("--level", action="store_true", help="test signed DC level decoding")
    case.add_argument("--ac", action="store_true", help="test category 1 AC map and coded-block decoding")
    args = parser.parse_args()
    tool = Path(shutil.which(args.verilator) or args.verilator).absolute()
    expected = LEVEL_EXPECTED if args.level else AC_EXPECTED if args.ac else EXPECTED
    result = run_level(args.work.resolve(), tool) if args.level else run(args.work.resolve(), tool, args.ac)
    report = args.work / expected.name
    report.write_text(json.dumps(result, indent=2) + "\n")
    if result != json.loads(expected.read_text()):
        raise ValueError("simulation differs from the checked receipt")
    print(report)
