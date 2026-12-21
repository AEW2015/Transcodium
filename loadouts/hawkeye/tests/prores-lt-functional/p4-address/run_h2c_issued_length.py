#!/usr/bin/env python3
"""Replay 256-byte H2C reads and split completions with the captured length."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess

from stage import replace
from stage_c2h_ar import H2C_SOURCE, HERE, PARENT, checked_deck, digest, h2c_candidate


LOADOUT = HERE.parents[2]
BENCH = LOADOUT / "transcoder/bench/native_dma/hawkeye_dma_h2c_tb.sv"
DONOR = LOADOUT / "quartus/hevc-av1-1080p-native-lease-address-v5" / H2C_SOURCE
BENCH_SHA = "479171bcf7c94f233ca5f92874e1888d2755b2674238b8256060972cb93fd577"
DONOR_SHA = "e75add6e9687592ba9470f55c93b98354895e0b8c84f9ea5ba36056cc8ed336c"
MEM_FILES = ("rtl/support/hawkeye_mem_pkg.sv", "prepared/emif/hawkeye_emif_batch.sv",
             "prepared/emif/hawkeye_emif_bridge.sv", "prepared/emif/hawkeye_emif_command_mux.sv",
             "prepared/emif/hawkeye_emif_read_window.sv")


def p4_testbench(output):
    template = BENCH.read_bytes()
    if digest(template) != BENCH_SHA:
        raise ValueError("the checked 128-byte H2C regression source changed")
    source = replace(template.decode(), """        issue(64'h100002000, 128);
        complete_tlp(32, 64, 128, 0, 8'h1e, 0);
        complete_tlp(96, 64, 64, 64, 8'h1e, 0);
        issue(64'h100002080, 64);
        complete_tlp(160, 64, 64, 0, 8'h1e, 0);""", """        issue(64'h100002000, 192);
        complete_tlp(32, 64, 192, 0, 8'h1e, 0);
        complete_tlp(96, 64, 128, 64, 8'h1e, 0);
        complete_tlp(160, 64, 64, 0, 8'h1e, 0);""")
    source = replace(source, "197 bytes using 3 PCIe reads", "197 bytes using 2 PCIe reads")
    source = replace(source, """        submit(64'h100002000, 256, 256, 0);
        issue(64'h100002000, 128);""", """        submit(64'h100002080, 256, 256, 0);
        issue(64'h100002080, 128);""")
    source = replace(source, """        for (int address = 0; address < MODEL_LENGTH; address += 128) begin
            issue(64'h100003000 + 64'(address), 128);
            complete_tlp(address, 128, 128, 0, 8'h1e, 0);
        end""", """        for (int address = 0; address < MODEL_LENGTH; address += 256) begin
            issue(64'h100003000 + 64'(address), 256);
            if ((address & 256) == 0) begin
                complete_tlp(address, 128, 256, 0, 8'h1e, 0);
                pcie_delay = 12;
                complete_tlp(address + 128, 128, 128, 0, 8'h1e, 0);
                pcie_delay = 150;
            end else begin
                complete_tlp(address, 256, 256, 0, 8'h1e, 0);
            end
        end""")
    output.write_text(source)


def run(control, output, tool):
    _, sources = checked_deck(control)
    if digest(DONOR.read_bytes()) != DONOR_SHA:
        raise ValueError("the tested HEVC H2C completion-length donor changed")
    original = sources[H2C_SOURCE]
    candidate = h2c_candidate(original)
    output.mkdir(parents=True)
    testbench = output / BENCH.name
    p4_testbench(testbench)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    results = []
    for name, source in (("control", original), ("candidate", candidate)):
        work = output / name
        work.mkdir()
        rtl = work / Path(H2C_SOURCE).name
        rtl.write_bytes(source)
        obj = work / "obj"
        with (work / "build.log").open("w") as log:
            subprocess.run([tool, "--binary", "--timing", "--assert", "-Wno-fatal", "--unroll-count", "512", "-j", "2",
                            "--top-module", "hawkeye_dma_h2c_tb", "--Mdir", obj,
                            *[control / name for name in MEM_FILES], rtl, testbench],
                           env=environment, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
        run_log = work / "run.log"
        with run_log.open("w") as log:
            result = subprocess.run([obj / "Vhawkeye_dma_h2c_tb"], cwd=work, stdout=log,
                                    stderr=subprocess.STDOUT, timeout=30)
        if result.returncode:
            raise ValueError(f"{name} H2C simulation failed, see {run_log}")
        transcript = run_log.read_text()
        checks = [line for line in transcript.splitlines() if line.startswith(("H2C", "HAWKEYE_H2C_PASS"))]
        if len(checks) != 3 or not checks[-1].startswith("HAWKEYE_H2C_PASS"):
            raise ValueError(f"{name} did not complete the 256-byte H2C regression")
        results.append(checks)
    if results[0] != results[1]:
        raise ValueError("H2C transfer accounting or completion cadence changed")
    return {"scope": "P4 captured issued size on full and split completions for up to 256-byte PCIe H2C reads",
            "base_id": PARENT, "physical_hardware": False, "control_sha256": digest(original),
            "candidate_sha256": digest(candidate), "hevc_donor_sha256": DONOR_SHA,
            "bench_source_sha256": BENCH_SHA, "p4_bench_sha256": digest(testbench.read_bytes()),
            "control_and_candidate": results[0]}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path, help="packed-address P4 model-project directory")
    parser.add_argument("output", type=Path, help="new scratch directory for both H2C models")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    tool = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    receipt = run(args.control.resolve(), args.output.resolve(), tool)
    result = args.output / "result.json"
    result.write_text(json.dumps(receipt, indent=2) + "\n")
    if receipt != json.loads((HERE / "h2c-issued-length-comparison.json").read_text()):
        raise ValueError("H2C issued-length comparison differs from the checked receipt")
    print(result)
