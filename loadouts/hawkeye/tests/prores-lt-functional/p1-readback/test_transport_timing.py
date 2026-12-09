#!/usr/bin/env python3
"""Check the exact P1 timing cuts for byte order, stalls and reset."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
from shutil import which
import subprocess
import sys

from stage_transport_timing import (BANK_A_CONTROL, BANK_A_TIMING_CUT, B_RESPONSE_BRIDGE, H2C, READBACK_BATCH,
                                    digest, readback_sources, response_sources, transport_sources)


HERE = Path(__file__).resolve().parent
LOADOUT = HERE.parents[2]
P4_TESTS = HERE.parent / "p4-address"


def run_case(tool, env, directory, top, sources, prefix):
    directory.mkdir()
    obj = directory / "obj"
    with (directory / "build.log").open("w") as log:
        subprocess.run(
            [tool, "--binary", "--timing", "--assert", "-Wno-fatal", "--unroll-count", "512",
             "-j", "2", "--top-module", top, "--Mdir", obj, *sources],
            env=env, cwd=directory, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=240,
        )
    with (directory / "run.log").open("w") as log:
        subprocess.run([obj / f"V{top}"], cwd=directory, stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=60)
    return [line for line in (directory / "run.log").read_text().splitlines() if line.startswith(prefix)]


def run(model, output, tool):
    candidate = transport_sources(model)
    env = run_path(str(LOADOUT / "tests/hevc-native-replay/replay.py"))["verilator_environment"](tool)
    sys.path.insert(0, str(P4_TESTS))
    try:
        p4 = run_path(str(P4_TESTS / "run_h2c_issued_length.py"))
    finally:
        sys.path.pop(0)
    output.mkdir()
    h2c_bench = output / "hawkeye_dma_h2c_tb.sv"
    p4["p4_testbench"](h2c_bench)
    bench = h2c_bench.read_text()
    marker = "    hawkeye_dma_h2c #("
    if bench.count(marker) != 1:
        raise ValueError("the reused H2C testbench no longer has the expected instance")
    h2c_bench.write_text(bench.replace(marker, "    logic read_data_offer;\n" + marker))
    retimed_h2c = output / Path(H2C).name
    retimed_h2c.write_bytes(candidate[H2C])
    h2c_dependencies = [model / name for name in p4["MEM_FILES"]]
    h2c = {
        name: run_case(tool, env, output / f"h2c-{name}", "hawkeye_dma_h2c_tb",
                       [*h2c_dependencies, rtl, h2c_bench], ("H2C", "HAWKEYE_H2C_PASS"))
        for name, rtl in (("control", model / H2C), ("retimed", retimed_h2c))
    }
    if h2c["control"] != h2c["retimed"] or len(h2c["retimed"]) != 3:
        raise ValueError("H2C accounting, error handling or cycle counts changed")

    template = (HERE / "bank_a_return_tb.sv.in").read_text()
    if template.count("RETURN_STAGES") != 1:
        raise ValueError("expected one Bank A design slot in the testbench")
    bank = {}
    buffer = model / "prepared/emif/hawkeye_pr_read_buffer.sv"
    for name, rtl in (("control", BANK_A_CONTROL), ("retimed", BANK_A_TIMING_CUT)):
        bench = output / f"bank-a-{name}.sv"
        bench.write_text(template.replace("RETURN_STAGES", rtl))
        bank[name] = run_case(tool, env, output / f"bank-a-{name}", "bank_a_return_tb",
                              [buffer, bench], "BANK_A_RETURN_")
        if len(bank[name]) != 2 or bank[name][-1] != "BANK_A_RETURN_RESET_PASS":
            raise ValueError(f"the {name} Bank A test failed to drain or reset")
    return {
        "scope": "Exact q116 parent sources and directed P1 timing-cut replay",
        "physical_hardware": False,
        "routed_timing": False,
        "h2c": h2c["retimed"],
        "bank_a": bank,
        "candidate_sha256": {name: digest(source) for name, source in candidate.items()},
    }


def run_response(model, output, tool):
    candidate = response_sources(model)[B_RESPONSE_BRIDGE]
    env = run_path(str(LOADOUT / "tests/hevc-native-replay/replay.py"))["verilator_environment"](tool)
    output.mkdir()
    candidate_path = output / Path(B_RESPONSE_BRIDGE).name
    candidate_path.write_bytes(candidate)
    sources = [model / "codec-rtl/native_stream_async_fifo.sv",
               model / "prepared/emif/hawkeye_pr_read_buffer.sv", HERE / "bank_a_write_response_tb.sv"]
    traces = {}
    for variant, bridge in (("control", model / B_RESPONSE_BRIDGE), ("retimed", candidate_path)):
        trace = run_case(tool, env, output / variant, "bank_a_write_response_tb", [bridge, *sources],
                         "BANK_A_WRITE_RESPONSE_PASS")
        if len(trace) != 1:
            raise ValueError(f"the {variant} B response test has no pass receipt")
        traces[variant] = trace[0]
    return {
        "scope": "Exact q116 RTL with asynchronous Bank A B-channel ordering, CDC wrap, backpressure and reset",
        "physical_hardware": False,
        "routed_timing": False,
        "response_replay": traces,
        "candidate_sha256": {B_RESPONSE_BRIDGE: digest(candidate)},
    }


def run_readback(model, output, tool):
    candidate = readback_sources(model)[READBACK_BATCH]
    baseline = run_path(str(HERE / "run.py"))
    env = run_path(str(LOADOUT / "tests/hevc-native-replay/replay.py"))["verilator_environment"](tool)
    output.mkdir()
    candidate_path = output / Path(READBACK_BATCH).name
    candidate_path.write_bytes(candidate)
    bench = output / baseline["TESTBENCH"].name
    bench.write_text(baseline["make_directed"](baseline["TESTBENCH"].read_text()))
    support = [model / name for name in baseline["SUPPORT"]]
    delays, traces = {}, {}
    for variant, source in (("control", model / READBACK_BATCH), ("retimed", candidate_path)):
        delays[variant], traces[variant] = baseline["run_model"](tool, env, output / variant, bench, source, support)
    response_sequence = baseline["response_sequence"]
    profiles = []
    for width, interleaved in sorted(baseline["PROFILES"]):
        key = width, interleaved
        old, new = traces["control"][key], traces["retimed"][key]
        writes = response_sequence(new, 5, 2)
        reads = response_sequence(new, 4, 3)
        if (writes != response_sequence(old, 5, 2) or reads != response_sequence(old, 4, 3) or
                delays["retimed"][key] != delays["control"][key] + 1):
            raise ValueError(f"the {width}-bit readback profile changed its responses or fence length")
        profiles.append({"memory_width": width, "interleaved": bool(interleaved),
                         "consecutive_verification_returns": 8, "alternating_corrupt_returns": 4,
                         "matched_b_responses": len(writes), "matched_r_responses": len(reads),
                         "control_last_native_r_to_first_b_cycles": delays["control"][key],
                         "retimed_last_native_r_to_first_b_cycles": delays["retimed"][key]})
    return {"scope": "Exact q116 Bank A readback operand capture and ordered error fencing",
            "physical_hardware": False, "routed_timing": False, "profiles": profiles,
            "candidate_sha256": {READBACK_BATCH: digest(candidate)}}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("parent_model", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--b-response", action="store_true", help="test the Bank A B channel cut")
    modes.add_argument("--readback-operands", action="store_true", help="test the Bank A comparator operands")
    args = parser.parse_args()
    tool = Path(which(args.verilator) or args.verilator).resolve(strict=True)
    path = args.output.resolve()
    if args.b_response:
        test = run_response
    elif args.readback_operands:
        test = run_readback
    else:
        test = run
    result = test(args.parent_model.resolve(strict=True), path, tool)
    (path / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(path / "result.json")


if __name__ == "__main__":
    main()
