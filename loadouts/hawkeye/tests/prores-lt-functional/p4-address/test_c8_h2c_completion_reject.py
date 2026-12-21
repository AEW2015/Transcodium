#!/usr/bin/env python3
"""Run the native H2C completion and staged-reject miter on the exact P4 leaf."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess
import sys

from stage import replace
from stage_c2h_ar import HERE, checked_deck, digest
from stage_c8_h2c_completion_reject import BASE, CONTROL_SHA, H2C, candidate, checked_sources


HAWKEYE = HERE.parents[2]
sys.path.append(str(HAWKEYE / "transcoder/av1/mode/stripe_quality"))
from test_q116_h2c_reject import BENCH, MEM_FILES, testbench


def compare(project, output, verilator):
    _, sources = checked_deck(project, BASE)
    original = sources[H2C]
    changed = candidate(original)
    output.mkdir()
    control = output / "hawkeye_dma_h2c_control.sv"
    revised = output / Path(H2C).name
    bench = output / BENCH
    control.write_text(replace(original.decode(), "module hawkeye_dma_h2c #(", "module hawkeye_dma_h2c_control #("))
    revised.write_bytes(changed)
    testbench(bench)
    test = bench.read_text().replace("read_data_offer", "read_offer")
    test = replace(test, "dut.capture_header || dut.capture_body", "dut.capture_low || dut.capture_high")
    bench.write_text(test)
    helper = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](verilator)
    environment = helper["verilator_environment"](tool)
    obj = output / "obj"
    with (output / "build.log").open("xb") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-Wno-fatal", "--unroll-count", "512", "-j", "1",
                        "--top-module", bench.stem, "--Mdir", obj, *(project / name for name in MEM_FILES),
                        control, revised, bench], env=environment, stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=220)
    trace = output / "run.log"
    with trace.open("xb") as log:
        subprocess.run([obj / f"V{bench.stem}"], cwd=output, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=40)
    text = trace.read_text()
    line, = re.findall(r"^H2C_CAPTURE_EXACT (.+)$", text, re.M)
    staged, = re.findall(r"^H2C_REJECT_STAGED one_cycle=(\d+)$", text, re.M)
    if "HAWKEYE_H2C_PASS " not in text:
        raise ValueError("the P4 completion scoreboard did not reach its endpoint")
    result = {"scope": "P4 native H2C exact transport with staged malformed completion retirement",
              "parent_base_id": BASE, "physical_hardware": False, "routed_timing_measured": False,
              "control_sha256": CONTROL_SHA, "candidate_sha256": digest(changed),
              "source_bench_sha256": digest(bench.read_bytes()), "trace_sha256": digest(trace.read_bytes()),
              "support_sha256": {name: digest(sources[name]) for name in MEM_FILES},
              "faults_retired_one_cycle_later": int(staged), "accepted_beat_and_transport_latency_delta_cycles": 0,
              "checks": {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)}}
    receipt = output / "result.json"
    receipt.write_text(json.dumps(result, indent=2) + "\n")
    checked_sources(original, receipt)
    print(receipt)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", required=True)
    args = parser.parse_args()
    compare(args.project.resolve(), args.output.resolve(), args.verilator)
