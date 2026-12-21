#!/usr/bin/env python3
"""Compare the P4 C2H read command under credit pressure and protocol faults."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess

from stage_c2h_ar import HERE, PARENT, SOURCE, candidate, checked_deck, digest


MEMORY = "rtl/support/hawkeye_mem_pkg.sv"
FIFO = "codec-rtl/native_stream_async_fifo.sv"
BENCH = HERE / "c2h_ar_tb.sv"
EXPECTED = "P4_C2H_AR_PASS requests=20 responses=75 burst_lengths=1_to_8 stalled_ar=1 stalled_r=1 fault_cases=5 reset_recovery=1"


def run(control, output, tool):
    _, sources = checked_deck(control)
    original = sources[SOURCE]
    registered = candidate(original)
    output.mkdir(parents=True)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    for name, source in (("control", original), ("candidate", registered)):
        work = output / name
        work.mkdir()
        rtl = work / Path(SOURCE).name
        rtl.write_bytes(source)
        obj = work / "obj"
        with (work / "build.log").open("w") as log:
            subprocess.run([tool, "--binary", "--timing", "--assert", "-Wno-TIMESCALEMOD", "-j", "2",
                            "--top-module", "c2h_ar_tb", "--Mdir", obj, control / MEMORY, control / FIFO, rtl, BENCH],
                           env=environment, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
        transcript = subprocess.check_output([obj / "Vc2h_ar_tb"], text=True, timeout=30)
        (work / "run.log").write_text(transcript)
        if transcript.splitlines().count(EXPECTED) != 1:
            raise ValueError(f"{name} did not reproduce the complete read-address regression")
    return {"scope": "P4 C2H memory-side registered read-address preparation with asynchronous core and DDR clocks",
            "base_id": PARENT, "physical_hardware": False, "control_sha256": digest(original),
            "candidate_sha256": digest(registered), "fifo_sha256": digest(sources[FIFO]),
            "memory_package_sha256": digest(sources[MEMORY]), "bench_sha256": digest(BENCH.read_bytes()),
            "control_and_candidate": EXPECTED}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path, help="packed-address P4 model-project directory")
    parser.add_argument("output", type=Path, help="new scratch directory for both models")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    tool = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    receipt = run(args.control.resolve(), args.output.resolve(), tool)
    result = args.output / "result.json"
    result.write_text(json.dumps(receipt, indent=2) + "\n")
    if receipt != json.loads((HERE / "c2h-ar-comparison.json").read_text()):
        raise ValueError("C2H read-address comparison differs from the checked receipt")
    print(result)
