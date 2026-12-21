#!/usr/bin/env python3
"""Check the exact 4e H2C BAR against staged descriptor writes and ACK clear."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from stage import replace
from stage_c2h_ar import digest
from stage_h2c_bar_descriptor import CONTROL_SHA, HERE, PARENT, SOURCE, candidate, checked_sources


BENCH = HERE / "h2c_bar_descriptor_tb.sv"
TOP = BENCH.stem


def run(project, output, verilator):
    manifest = json.loads((project / "preparation.json").read_bytes())
    if (manifest["expected_base_id"], manifest["boot_persona_id"], manifest["direct_files"][SOURCE]) != (PARENT, 4, CONTROL_SHA):
        raise ValueError("expected the exact 4e0730 P4 model")
    original = (project / SOURCE).read_bytes()
    revised = candidate(original)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay" / "replay.py"))["verilator_environment"]
    output.mkdir()
    staged = output / "hawkeye_dma_h2c_bar_staged.sv"
    staged.write_text(replace(revised.decode(), "module hawkeye_dma_h2c_bar ", "module hawkeye_dma_h2c_bar_staged "))
    obj = output / "obj"
    command = [verilator, "--binary", "--timing", "--assert", "-Wno-fatal", "-j", "1",
               "--top-module", TOP, "--Mdir", obj, project / SOURCE, staged, BENCH]
    with (output / "build.log").open("x") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, env=environment(verilator), check=True, timeout=160)
    completed = subprocess.run([obj / f"V{TOP}"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=15)
    (output / "run.log").write_bytes(completed.stdout)
    completed.check_returncode()
    lines = re.findall(rb"^P4_H2C_BAR_DESCRIPTOR_PASS cycles=(\d+) immediate_reads=(\d+)$", completed.stdout, re.M)
    if len(lines) != 1:
        raise ValueError("the H2C BAR test did not reach its completion marker")
    cycles, reads = map(int, lines[0])
    result = {"schema": 1, "scope": "P4 native H2C descriptor and already-qualified posted BAR writes",
              "base_id": PARENT, "physical_hardware": False, "clock_by_clock_exact": True,
              "control_sha256": CONTROL_SHA, "candidate_sha256": digest(revised),
              "testbench_sha256": digest(BENCH.read_bytes()), "driver_sha256": digest(Path(__file__).read_bytes()),
              "cycles_checked": cycles, "immediate_reads_checked": reads, "aperture_reads": 512,
              "directed_cases": ["consecutive descriptor writes and same-word overwrite", "immediate BAR read and GO",
                                 "reservation-ready wins at timeout", "command and release stalls", "unqualified and invalid ACK",
                                 "ACK followed immediately by a descriptor write", "unacquired timeout and bad target",
                                 "quarantine ignores ACK and preserves ownership", "reset with a pending descriptor write or clear"],
              "added_descriptor_visibility_cycles": 0, "h2c_completion_receive_path_changed": False}
    receipt = output / "result.json"
    receipt.write_text(json.dumps(result, indent=2) + "\n")
    checked_sources(original, receipt)
    return receipt


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", required=True, type=Path)
    args = parser.parse_args()
    print(run(args.project.resolve(), args.output.resolve(), args.verilator.resolve(strict=True)))
