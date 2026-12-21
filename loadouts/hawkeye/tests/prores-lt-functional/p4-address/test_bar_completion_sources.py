#!/usr/bin/env python3
"""Verify that split P4 BAR completion banks preserve exact bus and TX cycles."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from stage_bar_completion_sources import APP, BASE, BENCH, CONTROLS, sources
from stage_c2h_ar import HERE, digest, replace


SG = "rtl/support/native_sg_writer.sv"


def compare(project, output, verilator):
    changes = sources(project)
    output.mkdir()
    before, after = output / "control.sv", output / APP
    before.write_text(replace((project / APP).read_text(), "module hawkeye_native_dma_mailbox (",
                              "module hawkeye_native_dma_mailbox_control ("))
    after.write_bytes(changes[APP])
    tools = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))
    tool = tools["resolve_tool"](verilator)
    obj = output / "obj"
    with (output / "build.log").open("wb") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "-Wno-TIMESCALEMOD", "--top-module",
                        BENCH.stem, "--Mdir", obj, "-DHAWKEYE_DMA_SG=1", before, after, project / SG, BENCH],
                       env=tools["verilator_environment"](tool), stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=180)
    with (output / "run.log").open("wb") as log:
        subprocess.run([obj / f"V{BENCH.stem}"], cwd=output, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=30)
    line, = re.findall(r"^P4_SPLIT_COMPLETION_PASS (.+)$", (output / "run.log").read_text(), re.M)
    result = {"scope": "P4 BAR completion split snapshots, posted writes and TX cycle comparison", "parent_base_id": BASE,
              "physical_hardware": False, "routed_timing_verified": False,
              "variants": ["exact routed source", "split snapshots opt-in", "candidate defaults"],
              "control_sha256": CONTROLS, "candidate_sha256": {name: digest(data) for name, data in changes.items()},
              "testbench_sha256": digest(BENCH.read_bytes()), "sg_writer_sha256": digest((project / SG).read_bytes()),
              "checks": {name: int(value) for name, value in re.findall(r"(\w+)=(\d+)", line)}}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    compare(args.project.resolve(), args.output.resolve(), args.verilator)
