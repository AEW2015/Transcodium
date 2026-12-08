#!/usr/bin/env python3
"""Retire C2H burst bytes with a tail mask captured at read admission."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess

from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, replace, write_decks
from stage_response_cut import C2H


PARENT = "4ee8f66f67b50bc80fe0923d8b0b5e4b06e5d35484ff8e8e8305aca8581150b2"
QSF = f"{PROJECT}.qsf"
CONTROL_C2H = "f952c55a13c89351c8eaacb22a27b4e21e5580a5bf192b61e2f6553bc3d4c8b5"
BENCH = HERE / "burst_tail_tb.sv"
MEM = "rtl/support/hawkeye_mem_pkg.sv"


def candidate(original):
    if digest(original) != CONTROL_C2H:
        raise ValueError("expected the exact C6 C2H source")
    text = original.decode()
    text = replace(text, "    wire [31:0] bytes_remaining_in_burst = left - {24'd0, fill_index, 5'b0};",
                   """    logic [7:0] partial_at_slot;
    logic [31:0] partial_byte_valid;
    wire partial_burst = left < (READ_BURST ? 32'd256 : 32'd32) && |left[4:0];""")
    text = replace(text, "                            32'(lane) < bytes_remaining_in_burst ? response_data[lane*8 +: 8] : 8'd0;",
                   "                            !partial_at_slot[slot] || partial_byte_valid[lane] ? response_data[lane*8 +: 8] : 8'd0;")
    anchor = "    always_ff @(posedge clk) begin\n        if (capture_response) begin"
    return replace(text, anchor, """    // The AR handshake fixes the requested burst extent before any R beat
    // can reach the byte buffer. Only its partial final slot needs masking.
    always_ff @(posedge clk) begin
        if (mem_request.arvalid && mem_response.arready) begin
            partial_at_slot <= partial_burst ? 8'b1 << (offered_beats - 4'd1) : '0;
            for (int lane = 0; lane < 32; lane++)
                partial_byte_valid[lane] <= 5'(lane) < left[4:0];
        end
    end

""" + anchor).encode()


def replay(control, output, verilator):
    _, deck = checked_deck(control, PARENT)
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    output.mkdir()
    updated = output / "candidate.sv"
    update = candidate(deck[C2H])
    updated.write_bytes(update)
    baseline = output / "baseline.sv"
    baseline.write_text(replace(deck[C2H].decode(), "module hawkeye_dma_c2h #(", "module hawkeye_c2h_control #("))
    top = "burst_tail_tb"
    with (output / "compile.log").open("wb") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "-Wno-fatal", "--top-module", top,
                        "--Mdir", output / "obj", control / MEM, baseline, updated, BENCH], env=environment,
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
    transcript = output / "replay.log"
    with transcript.open("wb") as log:
        subprocess.run([output / "obj" / ("V" + top)], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=60)
    lines = [line for line in transcript.read_text().splitlines() if line.startswith("BURST_TAIL_PASS")]
    if set(lines) != {f"BURST_TAIL_PASS burst={mode} lengths=544 malformed=1 owner_loss=1" for mode in (0, 1)}:
        raise ValueError("the C2H burst tail regression did not cover both profiles")
    result = {"base_id": PARENT, "physical_hardware": False, "parent_c2h_sha256": CONTROL_C2H,
              "retimed_c2h_sha256": digest(update), "testbench_sha256": digest(BENCH.read_bytes()),
              "memory_package_sha256": digest(deck[MEM]), "checks": sorted(lines)}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


def stage(control, output, baseline, row_receipt=None):
    decks = {kind: checked_deck(control / kind, PARENT) for kind in ("model-project", "fit-project")}
    fit_plan, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if set(fit) != set(model) or any(data != model[name] for name, data in fit.items() if name != QSF):
        raise ValueError("C6 does not provide equivalent fit and model RTL sources")
    updated = candidate(fit[C2H])
    proof = json.loads(baseline.read_text())
    if (proof["base_id"] != PARENT or proof["retimed_c2h_sha256"] != digest(updated)
            or proof["testbench_sha256"] != digest(BENCH.read_bytes()) or len(proof["checks"]) != 2):
        raise ValueError("the C2H tail replay does not bind the staged source")
    changes = {C2H: updated}
    if row_receipt:
        from stage_row_slot import checked_candidate

        row_source = "codec-rtl/prores_half_nv12_bank2b.sv"
        changes[row_source] = checked_candidate(fit[row_source], row_receipt)
    identity = {**fit_plan["base_id_preimage"], "parent": PARENT,
                "payload_row_sources_sha256": {name: digest(data) for name, data in changes.items()}}
    print(write_decks(output, decks, changes, identity))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    compare = actions.add_parser("compare")
    change = actions.add_parser("stage")
    for command in (compare, change):
        command.add_argument("control", type=lambda value: Path(value).resolve())
        command.add_argument("output", type=lambda value: Path(value).resolve())
    compare.add_argument("--verilator", default="verilator")
    change.add_argument("receipt", type=Path)
    change.add_argument("--row-receipt", type=Path)
    args = parser.parse_args()
    if args.action == "compare":
        replay(args.control, args.output, args.verilator)
    else:
        stage(args.control, args.output, args.receipt, args.row_receipt)
