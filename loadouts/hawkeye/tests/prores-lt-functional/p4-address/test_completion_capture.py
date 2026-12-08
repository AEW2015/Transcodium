#!/usr/bin/env python3
"""Compare the original and dual-slot P4 BAR completion capture."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess

from stage import replace
from stage_c2h_ar import HERE, checked_deck, digest
from stage_verify_compare import PARENT


SOURCE = "hawkeye_native_dma_mailbox.sv"
SOURCE_SHA = "02405b9a519caef6fd63c6c52b5d513c5d986ba6e83c32e729fadde97e03ff3f"
SG = "rtl/support/native_sg_writer.sv"
BENCH = HERE / "completion_capture_tb.sv"
RECEIPT = HERE / "completion-capture-comparison.json"


def candidate(original):
    if digest(original) != SOURCE_SHA:
        raise ValueError("expected the exact P4 BAR completion source")
    source = replace(original.decode(), "    logic [31:0] completion_data;", """    logic completion_slot;
    logic [31:0] completion_data[2];""")
    source = replace(source, "next_tx_data[159:128] = completion_data;",
                     "next_tx_data[159:128] = completion_data[completion_slot];")
    source = replace(source, "    always_ff @(posedge clk) begin\n        if (reset || !link_up) begin", """    // An incoming BAR read always captures its data in the spare slot.
    // The existing acceptance gate only publishes the slot and header.
    always_ff @(posedge clk) begin
        if (bar_read)
            completion_data[!completion_slot] <= register_data(offset);
    end

    always_ff @(posedge clk) begin
        if (reset || !link_up) begin""")
    source = replace(source, "            completion_data <= 0;", "            completion_slot <= 0;")
    source = replace(source, "                completion_data <= register_data(offset);",
                     "                completion_slot <= !completion_slot;")
    return source.encode()


def source_proof(sources):
    updated = candidate(sources[SOURCE])
    return updated, {"control_sha256": digest(sources[SOURCE]), "candidate_sha256": digest(updated),
                     "sg_writer_sha256": digest(sources[SG]), "testbench_sha256": digest(BENCH.read_bytes())}


def compare(control, output, verilator):
    _, sources = checked_deck(control, PARENT)
    updated, evidence = source_proof(sources)
    output.mkdir()
    path = output / SOURCE
    path.write_bytes(updated)
    reference = output / "reference_mailbox.sv"
    reference.write_text(replace(sources[SOURCE].decode(), "module hawkeye_native_dma_mailbox (",
                                 "module hawkeye_native_dma_mailbox_control ("))
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    obj = output / "obj"
    with (output / "build.log").open("w") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "-Wno-TIMESCALEMOD",
                        "-DHAWKEYE_DMA_SG=1", "--top-module", BENCH.stem, "--Mdir", obj, reference,
                        path, control / SG, BENCH], env=environment, stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=180)
    run = subprocess.run([obj / f"V{BENCH.stem}"], cwd=output, text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    (output / "run.log").write_text(run.stdout)
    run.check_returncode()
    observed = re.search(r"^P4_COMPLETION_CAPTURE_PASS (.+)$", run.stdout, re.M)
    if not observed:
        raise ValueError("the P4 completion comparison did not finish")
    result = {"scope": "P4 BAR completion capture and transmit stalls", "base_id": PARENT, "hardware_run": False,
              **evidence, "observed": observed.group(1)}
    target = output / RECEIPT.name
    target.write_text(json.dumps(result, indent=2) + "\n")
    if RECEIPT.exists() and json.loads(RECEIPT.read_text()) != result:
        raise ValueError("the P4 completion comparison differs from the checked receipt")
    print(target)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    compare(args.control.resolve(), args.output.resolve(), args.verilator)
