#!/usr/bin/env python3
"""Verify the P1 registered AW comparison and duplicate address retirement."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil

from run import HAWKEYE, SOURCE, SUPPORT, TESTBENCH, digest, require, response_sequence, run_model
from stage import make_aw_candidate, make_aw_directed


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("readback_project", type=Path, help="checked V7 P1 model-project from staging")
    parser.add_argument("work", type=Path, help="fresh scratch output directory")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    project, work = args.readback_project.resolve(), args.work.resolve()
    tool = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    context = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))
    env = context["verilator_environment"](tool)
    reference = project / SOURCE
    support = [project / path for path in SUPPORT]
    work.mkdir()
    candidate = work / reference.name
    candidate.write_text(make_aw_candidate(reference.read_bytes()))
    bench = work / TESTBENCH.name
    bench.write_text(make_aw_directed(TESTBENCH.read_text()))
    old, old_trace = run_model(tool, env, work / "control", bench, reference, support)
    new, new_trace = run_model(tool, env, work / "candidate", bench, candidate, support)

    profiles = []
    for width, interleaved in sorted(old):
        key = (width, interleaved)
        writes = response_sequence(new_trace[key], 5, 2)
        reads = response_sequence(new_trace[key], 4, 3)
        require(new[key] == old[key], f"readback completion changed for {width}-bit mode {interleaved}")
        require(writes == response_sequence(old_trace[key], 5, 2) and
                reads == response_sequence(old_trace[key], 4, 3), f"response order changed on {width}-bit bridge")
        profiles.append({"native_width": width, "interleaved": bool(interleaved),
                         "last_native_r_to_first_b_cycles": new[key], "ordered_b_responses": len(writes),
                         "ordered_r_responses": len(reads)})
    for name in ("control", "candidate"):
        count = (work / name / "run.log").read_text().count("AW_MATCH_PARKED_DESCRIPTOR_PASS")
        require(count == len(profiles), f"{name} failed a pending same-address AW during retirement")
    report = {"scope": "Isolated native EMIF batch RTL simulation of registered AW comparison and duplicate retirement",
              "physical_hardware": False, "routed_timing_measured": False, "source_sha256": digest(reference),
              "candidate_sha256": digest(candidate), "testbench_sha256": digest(bench), "profiles": profiles}
    (work / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    print(work / "result.json")


if __name__ == "__main__":
    main()
