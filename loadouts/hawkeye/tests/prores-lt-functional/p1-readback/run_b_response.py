#!/usr/bin/env python3
"""Compare the registered B-response path against the AW candidate cycle by cycle."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil

from run import HAWKEYE, SUPPORT, TESTBENCH, digest, require, response_sequence, run_model
from run_tx_priority import verify
from stage import make_aw_directed
from stage_tx_priority import BATCH


def run(control, candidate, output, verilator):
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    env = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"](tool)
    support = [verify(control, path) for path in SUPPORT]
    for path, source in zip(SUPPORT, support, strict=True):
        require(digest(source) == digest(verify(candidate, path)), "EMIF support logic differs")
    original = verify(control, BATCH)
    registered = verify(candidate, BATCH)
    output.mkdir()
    bench = output / TESTBENCH.name
    bench.write_text(make_aw_directed(TESTBENCH.read_text()))
    control_delays, control_traces = run_model(tool, env, output / "control", bench, original, support)
    candidate_delays, candidate_traces = run_model(tool, env, output / "candidate", bench, registered, support)
    require(control_delays == candidate_delays and control_traces == candidate_traces,
            "the registered B responses changed an observable AXI or DDR cycle")
    profiles = []
    for (width, interleaved), trace in sorted(candidate_traces.items()):
        profiles.append({"memory_width": width, "interleaved": bool(interleaved), "identical_cycles": len(trace),
                         "b_responses_exact": len(response_sequence(trace, 5, 2)),
                         "last_native_r_to_first_b_cycles": candidate_delays[width, interleaved]})
    receipt = {"scope": "P1 registered B completion equivalence in isolated 256-bit and 512-bit EMIF models",
               "control_batch_sha256": digest(original), "candidate_batch_sha256": digest(registered),
               "testbench_sha256": digest(bench), "physical_hardware": False, "profiles": profiles}
    (output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for argument in ("control", "candidate", "output"):
        parser.add_argument(argument, type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    run(args.control, args.candidate, args.output, args.verilator)
