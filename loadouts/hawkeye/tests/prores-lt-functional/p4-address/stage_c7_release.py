#!/usr/bin/env python3
"""Stage or verify registered C2H completion retirement for exact P4 C7."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess

from stage import replace
from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks


PARENT = "d78f3535a36441eadf581cd5a2589c39d0cd8143ba0b55f6ed1743ba4110b1dd"
NATIVE = "prepared/native_dma/"
SOURCE = NATIVE + "hawkeye_dma_c2h_top.sv"
SOURCE_SHA = "a3a1d7bc946718793c29d21bb1f07e2c4be3e919467a6eb6dd28a139a9e760e6"
SUPPORT = ("rtl/support/hawkeye_mem_pkg.sv", "rtl/support/hawkeye_frame_pkg.sv",
           "codec-rtl/native_stream_async_fifo.sv", NATIVE + "hawkeye_c2h_burst_read_cdc.sv",
           NATIVE + "hawkeye_dma_c2h.sv")
BENCH = HERE.parents[1] / "hevc-native-replay/directed/c2h_drop_tb.sv"
BENCH_SHA = "469713fa8dde07b1c2b309326b2903154ea63b4a0d573c33028a4247853d5ebb"
RECEIPT = HERE / "c7-release-directed.json"


def candidate(original):
    if digest(original) != SOURCE_SHA:
        raise ValueError("expected exact P4 C7 C2H BAR assembly")
    source = replace(original.decode(),
                     "    assign done_ready = state == WAIT_ACK && bar_write && bar_address == ACK && bar_writedata == 1;",
                     """    wire host_ack = bar_write && bar_address == ACK && bar_writedata == 1;
    // The registered release state confirms the host has acknowledged the marker.
    // The child can retire here while the outer FSM returns the held lease.
    assign done_ready = release_valid;""")
    source = replace(source, "WAIT_ACK: if (done_ready)", "WAIT_ACK: if (host_ack)")
    source = replace(source, "NOT_ACQUIRED: if (bar_write && bar_address == ACK && bar_writedata == 1)",
                     "NOT_ACQUIRED: if (host_ack)")
    return source.encode()


def testbench(buffered):
    original = BENCH.read_bytes()
    if digest(original) != BENCH_SHA:
        raise ValueError("expected the pinned lease/drop testbench")
    source = original.decode().replace("tx_data_offer", "tx_offer").replace("64'h40f40000", "64'h41500000")
    source = replace(source, "    logic reset_n = 0, link_up", "    wire [1:0] memory_reset_n = {2{reset_n}};\n"
                     "    logic reset_n = 0, link_up")
    source = replace(source, "    int reads = 0, posts = 0;", """    int reads = 0, posts = 0;
    int cycles = 0, returns = 0;
    always @(posedge core_clk) begin
        if (reset_n) begin
            cycles++;
            if (release_valid && release_ready) returns++;
            $display("C7_TRACE %0d %0d %h %b %h %b %h %b %h %h", cycles,
                     $time, bar_address, {bar_write, bar_selected, dma_busy, release_valid, release_valid && release_ok},
                     bar_readdata, {reserve_valid, reserve_valid && reserve_bank}, reserve_valid ? reserve_tag : '0,
                     {tx_valid, tx_issue, tx_valid && tx_sop, tx_valid && tx_eop}, tx_valid ? tx_tlp : '0,
                     tx_valid ? tx_empty : '0);
        end
    end
    always @(posedge bank_b_clk)
        if (reset_n && (bank_b.arvalid || bank_b.rready))
            $display("C7_TRACE DDR %0d %b %h %h %h", $time, {bank_b.arvalid, bank_b.rready},
                     bank_b.arvalid ? bank_b.araddr : '0, bank_b.arvalid ? bank_b.arlen : '0,
                     bank_b.arvalid ? bank_b.arid : '0);""")
    source = replace(source, "        write_word(12'h4e8, 1);\n        if (!release_valid)", """        write_word(12'h4e8, 2);
        expect_word(12'h4d8, 1, 3);
        write_word(12'h4e0, 1);
        expect_word(12'h4d8, 1, 3);
        if (release_valid || !dut.done_valid) $fatal(1, "invalid ACK retired the DMA result");
        write_word(12'h4e8, 1);
        if (dut.done_valid != 1'b""" + str(int(buffered)) + """)
            $fatal(1, "child retirement did not follow the expected edge");
        if (!release_valid)""")
    source = replace(source, "        repeat (3) @(negedge core_clk);\n        if (!release_valid)", """        @(negedge core_clk);
        if (dut.done_valid) $fatal(1, "child did not retire in RELEASE");
        repeat (2) @(negedge core_clk);
        if (!release_valid)""")
    source = replace(source, "        hold_tx = 1;", """        // An acquired bad range may return with ready already high.
        reserve_length = 40;
        configure(9);
        reserve_ready = 1;
        @(negedge core_clk);
        reserve_ready = 0;
        repeat (4) @(negedge core_clk);
        expect_word(12'h4d8, 1, 32'h107);
        write_word(12'h4e8, 1);
        if (!release_valid || release_ok) $fatal(1, "bad range release incorrectly succeeded");
        @(negedge core_clk);
        expect_word(12'h4d8, 1, 0);
        if (dut.done_valid || returns != 2 || reads != 1 || posts != 2)
            $fatal(1, "always-ready release was lost or posted bytes");
        reserve_length = 9;
        hold_tx = 1;""")
    source = replace(source, "        $display(\"P2_C2H_DROP_PASS", """        if (returns != 2 || reads != 2 || posts != 2)
            $fatal(1, "unexpected lease or posted write accounting");
        $display("C7_RELEASE_PASS cycles=%0d reads=%0d posts=%0d lease_returns=%0d", cycles, reads, posts, returns);
        $display("P2_C2H_DROP_PASS""")
    return source.encode()


def compare(control, output, simulator):
    _, sources = checked_deck(control, PARENT)
    updated = candidate(sources[SOURCE])
    tool = Path(shutil.which(simulator) or simulator).resolve(strict=True)
    env = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    output.mkdir()
    traces, verdicts = [], []
    for changed in (False, True):
        work = output / ("candidate" if changed else "control")
        work.mkdir()
        rtl = work / Path(SOURCE).name
        rtl.write_bytes(updated if changed else sources[SOURCE])
        bench = work / BENCH.name
        bench.write_bytes(testbench(changed))
        obj = work / "obj"
        with (work / "build.log").open("w") as log:
            subprocess.run([tool, "--binary", "--timing", "--assert", "-Wno-TIMESCALEMOD", "-j", "1",
                            "--top-module", "hawkeye_dma_c2h_top_tb", "--Mdir", obj,
                            *(control / name for name in SUPPORT), rtl, bench],
                           env=env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
        run = subprocess.run([obj / "Vhawkeye_dma_c2h_top_tb"], cwd=work, text=True, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=30)
        (work / "run.log").write_text(run.stdout)
        run.check_returncode()
        traces.append([line for line in run.stdout.splitlines() if line.startswith("C7_TRACE ")])
        verdicts.append([line for line in run.stdout.splitlines() if line.startswith("C7_RELEASE_PASS ")])
    if traces[0] != traces[1] or verdicts[0] != verdicts[1] or len(verdicts[0]) != 1:
        raise ValueError("C7 lease trace or directed assertions differ")
    result = {**source_evidence(sources), "physical_hardware": False, "trace_samples": len(traces[0]),
              "trace_sha256": digest(("\n".join(traces[0]) + "\n").encode()), "observed": verdicts[0][0]}
    proof = output / RECEIPT.name
    proof.write_text(json.dumps(result, indent=2) + "\n")
    if RECEIPT.exists() and json.loads(RECEIPT.read_text()) != result:
        raise ValueError("C7 lease trace differs from the published receipt")
    print(proof)


def source_evidence(sources):
    return {"base_id": PARENT, "sources": {name: digest(sources[name]) for name in (*SUPPORT, SOURCE)},
            "candidate_sha256": digest(candidate(sources[SOURCE])),
            "original_testbench_sha256": BENCH_SHA,
            "testbenches_sha256": [digest(testbench(changed)) for changed in (False, True)]}


def stage(control, output):
    decks = {name: checked_deck(control / name, PARENT) for name in ("fit-project", "model-project")}
    fit, fit_sources = decks["fit-project"]
    _, model_sources = decks["model-project"]
    if any(data != model_sources[name] for name, data in fit_sources.items() if name != f"{PROJECT}.qsf"):
        raise ValueError("C7 fit and model sources differ")
    proof = json.loads(RECEIPT.read_text())
    if any(proof[key] != value for key, value in source_evidence(fit_sources).items()):
        raise ValueError("staging sources differ from directed comparison")
    updated = candidate(fit_sources[SOURCE])
    identity = {**fit["base_id_preimage"], "parent": PARENT, "p4_c2h_release_retirement_sha256": digest(updated)}
    print(write_decks(output, decks, {SOURCE: updated}, identity))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("compare", "stage"))
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if args.action == "compare":
        compare(args.control.resolve(), args.output.resolve(), args.verilator)
    else:
        stage(args.control.resolve(), args.output.resolve())
