#!/usr/bin/env python3
"""Compare exact P2 BAR read and posted-write cycles with and without aperture predecode."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
import shutil
import subprocess

from stage_h2c_bar_select import APP, BAR, SOURCE_SHA, candidate, checked_candidate
from stage_h2c_count import P2_BASE, digest
from stage_joined import replay
from stage_leaf import replace


HERE = Path(__file__).resolve().parent
BENCH = HERE / "h2c_bar_select_tb.sv"
SCATTER = "rtl/support/native_sg_writer.sv"


def run(project, output, simulator):
    preparation = json.loads((project / "preparation.json").read_text())
    if (preparation["expected_base_id"], preparation["boot_persona_id"]) != (P2_BASE, 2):
        raise ValueError("expected the exact P2 BAR project")
    original = {name: (project / name).read_bytes() for name in SOURCE_SHA}
    revised = candidate(original)
    scatter = (project / SCATTER).read_bytes()
    if digest(scatter) != preparation["direct_files"][SCATTER]:
        raise ValueError("legacy scatter writer differs from exact P2 preparation")

    output.mkdir(parents=True)
    staged = []
    for name in (APP, BAR):
        module = Path(name).stem
        path = output / f"{module}_predecoded.sv"
        path.write_text(replace(revised[name].decode(), f"module {module} ", f"module {module}_predecoded "))
        staged.append(path)
    top = "p2_h2c_bar_select_tb"
    obj = output / "obj"
    with (output / "build.log").open("x") as log:
        subprocess.run([simulator, "--binary", "--timing", "--assert", "-Wno-fatal", "-j", "1", "--top-module", top,
                        "-DHAWKEYE_DMA_SG", "--Mdir", obj, project / SCATTER, project / APP, project / BAR, *staged, BENCH],
                       stdout=log, stderr=subprocess.STDOUT, env=replay.verilator_environment(simulator), check=True, timeout=180)
    log_path = output / "run.log"
    with log_path.open("x") as log:
        subprocess.run([obj / f"V{top}"], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=30)
    matched = re.findall(r"^P2_H2C_BAR_SELECT_PASS cycles=(\d+) sweep=512 dynamic_reads=8 writes=8 tx_stall_cycles=(\d+)$",
                         log_path.read_text(), re.M)
    if len(matched) != 1:
        raise ValueError("the P2 H2C BAR select regression did not exercise all addresses, live status and the stalled snapshot")
    cycles, stalls = map(int, matched[0])
    result = {"schema": 1, "scope": "exact P2 mailbox and H2C BAR predecode with a matched queued response edge",
              "base_id": P2_BASE, "physical_hardware": False, "clock_by_clock_exact": True,
              "control_source_sha256": SOURCE_SHA, "candidate_source_sha256": {name: digest(data) for name, data in revised.items()},
              "scatter_sha256": digest(scatter), "driver_sha256": digest(Path(__file__).read_bytes()),
              "testbench_sha256": digest(BENCH.read_bytes()), "cycles_checked": cycles,
              "aperture_reads": 512, "dynamic_reads": 8, "posted_writes": 8, "stalled_tx_cycles": stalls}
    proof = output / "result.json"
    proof.write_text(json.dumps(result, indent=2) + "\n")
    checked_candidate(original, proof)
    return proof


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="sealed P2 0d7d project")
    parser.add_argument("output", type=Path, help="new regression directory")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    tool = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    print(run(args.project.resolve(), args.output.resolve(), tool))
