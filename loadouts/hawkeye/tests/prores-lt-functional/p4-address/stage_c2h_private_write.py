#!/usr/bin/env python3
"""Remove the shared reset qualifier from C2H private slot writes."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from stage_c2h_ar import HERE, checked_deck, digest, replace
from stage_response_cut import C2H


BASE = "2725128040a22ac530e324c321c5aa2a64b5ee64129cb25038cdd52b87462b00"
CONTROL = "378bb639d31f6914ca4cdf00bce4358d80e890ddc82ed9e7eca17bea8a5eb494"
BENCH = HERE / "c2h_private_write_tb.sv"
DIRECTED = HERE / "c8-c2h-private-write-directed.json"
MEM = "rtl/support/hawkeye_mem_pkg.sv"
OLD = "if (reset_n && state == WAIT_DATA && response_pending && response_good)"
NEW = "if (state == WAIT_DATA && response_pending && response_good)"


def private_write(original):
    if digest(original) != CONTROL:
        raise ValueError("expected the exact fitted P4 C2H engine")
    source = replace(original.decode(), OLD, NEW)
    return replace(source,
                   "    // A speculative buffer write on that edge remains private in quarantine.",
                   "    // A speculative buffer write on that edge remains private in quarantine.\n"
                   "    // State and response_pending reset asynchronously. Each burst refills\n"
                   "    // every slot it can send, so the private storage needs no reset qualifier.").encode()


def checked_sources(original):
    changed = private_write(original)
    proof = json.loads(DIRECTED.read_text())
    if (proof["base_id"] != BASE or proof["physical_hardware"] or proof["control_sha256"] != CONTROL or
            proof["candidate_sha256"] != digest(changed) or
            proof["testbench_sha256"] != digest(BENCH.read_bytes()) or
            proof["compared_cycles"] < 200 or proof["completed_transfers"] != 4 or
            proof["faults"] != 3 or proof["aborted_transfers"] != 3):
        raise ValueError("the C2H private write cut does not match the directed proof")
    return {C2H: changed}


def directed(project, output, verilator):
    _, sources = checked_deck(project, BASE)
    original = sources[C2H]
    changed = private_write(original)
    output.mkdir()
    control = output / "control.sv"
    candidate = output / "candidate.sv"
    control.write_bytes(original)
    candidate.write_text(replace(changed.decode(), "module hawkeye_dma_c2h #(", "module c2h_private_write_candidate #("))
    helper = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](verilator)
    environment = helper["verilator_environment"](tool)
    obj = output / "obj"
    top = "c2h_private_write_tb"
    with (output / "build.log").open("wb") as stream:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "-Wno-fatal", "--top-module", top,
                        "--Mdir", obj, project / MEM, control, candidate, BENCH], env=environment,
                       stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=180)
    log = output / "replay.log"
    with log.open("wb") as stream:
        subprocess.run([obj / f"V{top}"], env=environment, stdout=stream, stderr=subprocess.STDOUT,
                       check=True, timeout=30)
    line, = re.findall(r"^C2H_PRIVATE_WRITE_PASS (.+)$", log.read_text(), re.M)
    counts = {key: int(value) for key, value in re.findall(r"([a-z_]+)=(\d+)", line)}
    result = {"scope": "Cycle-equivalent C2H control and private payload write enable with an independent byte check",
              "base_id": BASE, "physical_hardware": False, "routed_timing_measured": False,
              "control_sha256": CONTROL, "candidate_sha256": digest(changed),
              "testbench_sha256": digest(BENCH.read_bytes()), "transcript_sha256": digest(log.read_bytes()), **counts}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    directed(args.project.resolve(), args.output.resolve(), args.verilator)
