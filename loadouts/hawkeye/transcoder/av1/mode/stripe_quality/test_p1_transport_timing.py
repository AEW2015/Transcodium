#!/usr/bin/env python3
"""Exercise the q118 C2H limit and write-credit change on the exact staged RTL."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess

from stage_p1_transport_timing import ARBITER, C2H, PARENT, PINS, retime_c2h, retime_write_credit
from stage_p1_wide_av1 import paired_sources, sha


HAWKEYE = Path(__file__).resolve().parents[4]
BENCH = HAWKEYE / "transcoder/bench/native_dma"


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("control", "candidate", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.output.mkdir(mode=0o700)
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    env = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    baseline, _, _ = paired_sources(args.control)
    revision, _, _ = paired_sources(args.candidate)
    if baseline != PARENT:
        raise ValueError("the q118 transport control differs")
    cases = ((C2H, BENCH / "hawkeye_dma_c2h_tb.sv", "TEST_WIDE", "HAWKEYE_C2H_PASS", retime_c2h),
             (ARBITER, BENCH / "slots/hawkeye_dma_bank_arbiter_tb.sv", "DEFER_FULL_WRITE",
              "HAWKEYE_DMA_BANK_ARBITER_PASS", retime_write_credit))
    result = {"scope": "source-paired native q118 transport unit simulations", "hardware_run": False,
              "control_base_id": baseline, "candidate_base_id": revision, "checks": {}}
    for relative, bench, parameter, sentinel, transform in cases:
        name = Path(relative).stem
        control = (args.control / "fit-project" / relative).read_bytes()
        candidate = (args.candidate / "fit-project" / relative).read_bytes()
        if sha(control) != PINS[relative] or transform(control.decode()).encode() != candidate:
            raise ValueError(f"the exact {name} source pair differs")
        checks = {"control_rtl_sha256": sha(control), "candidate_rtl_sha256": sha(candidate),
                  "testbench_sha256": sha(bench.read_bytes())}
        for label, profile in (("control", args.control), ("candidate", args.candidate)):
            project = profile / "fit-project"
            sources = [project / "rtl/support/hawkeye_mem_pkg.sv"]
            if relative == C2H:
                emif = project / "prepared/emif"
                sources.extend(emif / f"hawkeye_emif_{suffix}.sv"
                               for suffix in ("bridge", "read_window", "command_mux", "batch"))
            parameter_value = int(relative == C2H or label == "candidate")
            work = args.output / f"{name}-{label}"
            work.mkdir()
            with (work / "build.log").open("wb") as log:
                subprocess.run([verilator, "--binary", "--timing", "--timescale", "1ns/1ps", "-j", "1", "-Wall",
                                "-Wno-UNUSEDSIGNAL", "-Wno-UNUSEDPARAM", "-Wno-PINCONNECTEMPTY", "-Wno-BLKSEQ",
                                "-Wno-SYNCASYNCNET", "-Wno-UNSIGNED", f"-G{parameter}=1'b{parameter_value}",
                                "--top-module", bench.stem, "--Mdir", work / "obj", *sources, project / relative, bench],
                               env=env(verilator), stdout=log, stderr=subprocess.STDOUT, check=True)
            trace = subprocess.check_output([work / "obj" / f"V{bench.stem}"], text=True, cwd=work)
            (work / "test.log").write_text(trace)
            passed = [line for line in trace.splitlines() if line.startswith(sentinel)]
            if len(passed) != 1:
                raise ValueError(f"the {name} {label} model did not reach its completion check")
            checks[label] = passed[0]
        result["checks"][name] = checks
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
