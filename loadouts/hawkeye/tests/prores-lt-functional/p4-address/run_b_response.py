#!/usr/bin/env python3
"""Compare direct and registered responses at the P4 DMA bank arbiter."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess

from stage_b_response import BUFFER, HERE, PARENT, SOURCE, candidate, checked_deck, digest


MEMORY = "rtl/support/hawkeye_mem_pkg.sv"
BENCH = HERE / "b_response_tb.sv"


def run(control, output, tool):
    _, sources = checked_deck(control, PARENT)
    original = sources[SOURCE]
    registered = candidate(original)
    output.mkdir(parents=True)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    observed = {}
    for buffered, (name, source) in enumerate((("control", original), ("candidate", registered))):
        work = output / name
        work.mkdir()
        rtl = work / Path(SOURCE).name
        rtl.write_bytes(source)
        obj = work / "obj"
        with (work / "build.log").open("w") as log:
            subprocess.run([tool, "--binary", "--timing", "--assert", "-Wno-TIMESCALEMOD", "-j", "2",
                            f"-GBUFFERED=1'b{buffered}", "--top-module", "b_response_tb", "--Mdir", obj,
                            control / MEMORY, control / BUFFER, rtl, BENCH],
                           env=environment, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
        transcript = subprocess.check_output([obj / "Vb_response_tb"], text=True, timeout=30)
        (work / "run.log").write_text(transcript)
        expected = (f"P4_REGISTERED_B_PASS buffered={buffered} codec=3 upload=1 stall=1 split_writes=1 "
                    "fault_cases=2 reset_flush=1")
        if transcript.splitlines().count(expected) != 1:
            raise ValueError(f"{name} did not reproduce the complete write-response regression")
        observed[name] = expected
    return {"scope": "P4 DMA Bank A codec write-response buffer, Verilator directed comparison",
            "base_id": PARENT, "physical_hardware": False, "control_sha256": digest(original),
            "candidate_sha256": digest(registered), "buffer_sha256": digest(sources[BUFFER]),
            "memory_package_sha256": digest(sources[MEMORY]), "bench_sha256": digest(BENCH.read_bytes()),
            "observed": observed}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path, help="writer-ingress P4 model-project directory")
    parser.add_argument("output", type=Path, help="new scratch directory")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    tool = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    receipt = run(args.control.resolve(), args.output.resolve(), tool)
    result = args.output / "result.json"
    result.write_text(json.dumps(receipt, indent=2) + "\n")
    if receipt != json.loads((HERE / "registered-b-comparison.json").read_text()):
        raise ValueError("write-response comparison differs from the checked receipt")
    print(result)
