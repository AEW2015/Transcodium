#!/usr/bin/env python3
"""Stage a Bank A native command reset release at the routed 4dd boundary."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil

from stage import replace
from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks
from stage_read_token import simulate


BASE = "4dd19d0100b8fe6b3bcf72e70483c765ce8a2088098ad886d521b4868cd68cf2"
EMIF = "prepared/emif/hawkeye_codec_emif.sv"
BUFFER = "prepared/emif/hawkeye_pr_read_buffer.sv"
CONTROL = {EMIF: "0169634b65cd79b1b03f0deb5ff7f12b05e7c718be148f553a6614607ca7cb92",
           BUFFER: "8254beba684028ad62ab825259eb3ceafcc67e101610a6fe470d14a43523d659"}
READY = "    assign a_memory_ready = a_memory_reset_n && a_cal_success && !a_cal_failed;\n"
LOCAL_RELEASE = """    // Keep the hard PHY reset's setup path off the local command flow control.
    // Assert immediately and release on the first Bank A user-clock edge.
    (* preserve *) logic a_native_reset_n;
    wire a_native_calibrated = a_native_reset_n && a_cal_success && !a_cal_failed;
    always_ff @(posedge a_memory_clk or negedge a_memory_reset_n) begin
        if (!a_memory_reset_n) a_native_reset_n <= 1'b0;
        else a_native_reset_n <= 1'b1;
    end
"""
BENCH = HERE / "bank_a_native_release_tb.sv"
DIRECTED = HERE / "c8-bank-a-native-release-directed.json"


def native_release(source):
    text = replace(source.decode(), READY, READY + LOCAL_RELEASE)
    text = replace(text, ".calibrated(a_memory_ready),\n        .idle(a_bridge_idle)",
                   ".calibrated(a_native_calibrated),\n        .idle(a_bridge_idle)")
    text = replace(text, "        .clk(a_memory_clk), .reset_n(a_memory_reset_n),\n"
                   "        .input_valid(a_command_read || a_command_write)",
                   "        .clk(a_memory_clk), .reset_n(a_native_reset_n),\n"
                   "        .input_valid(a_command_read || a_command_write)")
    text = replace(text, ".clk(a_memory_clk), .reset_n(a_memory_reset_n), .calibrated(a_memory_ready),",
                   ".clk(a_memory_clk), .reset_n(a_native_reset_n), .calibrated(a_native_calibrated),")
    return text.encode()


def sources_and_proof(sources):
    if any(digest(sources[name]) != expected for name, expected in CONTROL.items()):
        raise ValueError("expected the exact 4dd Bank A EMIF wrapper and command buffer")
    candidate = {EMIF: native_release(sources[EMIF])}
    proof = {"parent_base_id": BASE, "control_sha256": CONTROL,
             "candidate_sha256": {path: digest(data) for path, data in candidate.items()},
             "testbench_sha256": digest(BENCH.read_bytes())}
    return candidate, proof


def test_module(wrapper, suffix):
    ready_begin = wrapper.index(READY)
    ready_end = wrapper.index("    wire [255:0] a_amm_writedata;", ready_begin)
    cal_begin = wrapper.index("        .calibrated(", wrapper.index(" a_bridge (")) + len("        .calibrated(")
    calibrated = wrapper[cal_begin:wrapper.index(")", cal_begin)]
    fifo = wrapper.index("    hawkeye_pr_read_buffer #(.WIDTH(321)")
    tail = wrapper.index("    assign a_idle =", fifo)
    return f"""module bank_a_native_release_{suffix} (
    input logic a_memory_clk, a_memory_reset_n, a_cal_success, a_cal_failed, a_amm_ready,
    input logic txn_valid, txn_write,
    input logic [319:0] txn_payload,
    output logic a_memory_ready, txn_ready, a_command_ready, a_amm_read, a_amm_write,
    output logic [319:0] hmc_payload,
    output logic idle
);
    wire a_command_read, a_command_write, a_command_valid, a_command_empty, a_launch_write;
    wire a_launch_ready, a_launch_empty;
    wire [319:0] a_launch_payload;
    wire [24:0] a_command_address, a_amm_address;
    wire [255:0] a_command_data, a_amm_writedata;
    wire [31:0] a_command_byteenable, a_amm_byteenable;
    wire [6:0] a_command_burst, a_amm_burstcount;
{wrapper[ready_begin:ready_end]}    assign txn_ready = {calibrated} && a_command_ready;
    assign a_command_read = {calibrated} && txn_valid && !txn_write;
    assign a_command_write = {calibrated} && txn_valid && txn_write;
    assign {{a_command_address, a_command_data, a_command_byteenable, a_command_burst}} = txn_payload;
    assign hmc_payload = {{a_amm_address, a_amm_writedata, a_amm_byteenable, a_amm_burstcount}};
{wrapper[fifo:tail]}    assign idle = a_command_empty && a_launch_empty;
endmodule
"""


def compare(control, output, verilator):
    _, sources = checked_deck(control, BASE)
    changes, proof = sources_and_proof(sources)
    output.mkdir()
    old = sources[EMIF].decode()
    new = changes[EMIF].decode()
    start = old.index("// verilator lint_off DECLFILENAME\n// Keep native read/write strobes")
    rtl = output / "bank_a_native_release_control.sv"
    rtl.write_text(test_module(old, "control") + test_module(new, "candidate") + old[start:])
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    observed = simulate(tool, environment, output / "directed", BENCH, ["-Wno-DECLFILENAME"],
                        [control / BUFFER, rtl], "P4_BANK_A_NATIVE_RELEASE_PASS ")
    result = {"scope": "Exact 4dd Bank A native command and HMC launch reset-release boundary, Verilator",
              **proof, "observed": observed, "rtl_test_module_sha256": digest(rtl.read_bytes()),
              "physical_hardware": False, "routed_timing_measured": False}
    receipt = output / "result.json"
    receipt.write_text(json.dumps(result, indent=2) + "\n")
    if DIRECTED.exists() and json.loads(DIRECTED.read_text()) != result:
        raise ValueError("Bank A native release replay differs from its checked receipt")
    print(receipt)


def checked_sources(sources):
    changes, proof = sources_and_proof(sources)
    receipt = json.loads(DIRECTED.read_text())
    if any(receipt.get(key) != value for key, value in proof.items()):
        raise ValueError("the local Bank A release differs from its source-pinned regression")
    return changes


def stage(control, output):
    decks = {name: checked_deck(control / name, BASE) for name in ("fit-project", "model-project")}
    prep, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if fit.keys() != model.keys() or any(fit[name] != model[name] for name in fit if name != f"{PROJECT}.qsf"):
        raise ValueError("P4 fit and model source lists differ")
    changes = checked_sources(fit)
    identity = {**prep["base_id_preimage"], "parent": BASE, "p4_bank_a_native_release_sha256": digest(changes[EMIF]),
                "p4_bank_a_native_release_receipt_sha256": digest(DIRECTED.read_bytes())}
    base = write_decks(output, decks, changes, identity)
    for name in decks:
        checked_deck(output / name, base)
    return base


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("compare", "stage"))
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if args.mode == "compare":
        compare(args.control.resolve(), args.output.resolve(), args.verilator)
    else:
        print(stage(args.control.resolve(), args.output.resolve()))
