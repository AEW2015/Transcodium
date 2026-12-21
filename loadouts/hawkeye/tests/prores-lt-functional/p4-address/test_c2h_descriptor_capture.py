#!/usr/bin/env python3
"""Compare P4 descriptor acceptance, lease, payload and reset cycle-for-cycle."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import subprocess

from stage_c2h_ar import HERE, digest, replace
from stage_c2h_descriptor_capture import P4_BASE, TOP, sources
from stage_response_cut import C2H
from test_c2h_burst_width import CDC, FIFO, MEM


LOADOUT = HERE.parents[2]
BENCH = LOADOUT / "transcoder/bench/native_dma/hawkeye_dma_c2h_top_tb.sv"
FRAME = "rtl/support/hawkeye_frame_pkg.sv"


def directed_bench():
    original = BENCH.read_text()
    original = replace(original, ".RESERVE_TIMEOUT(32)) dut (.*);",
                       ".RESERVE_TIMEOUT(32)) dut (.memory_reset_n({2{reset_n}}), .tx_offer(), .*);")
    original = replace(original, "64'h40f40000", "64'h41500000")
    plan = """        write_word(12'h490, 32'hf000);
        write_word(12'h498, 1);
        write_word(12'h4a0, 36);
        write_word(12'h4a8, 32'hffff0aca);
        write_word(12'h4b0, 1);
        write_word(12'h4b8, 7);
        write_word(12'h4c0, epoch);
        write_word(12'h4c8, 45);
        write_word(12'h4d0, 1);"""
    burst = """        write_word(12'h4b0, 1);
        write_word(12'h4b8, 7);
        write_word(12'h4c0, epoch);
        write_word(12'h4c8, 45);
        for (int word_index = 0; word_index < 6; ++word_index) begin
            @(negedge core_clk);
            bar_write = 1;
            case (word_index)
                0: {bar_address, bar_writedata} = {12'h490, 32'hbad00000};
                1: {bar_address, bar_writedata} = {12'h490, 32'hf000};
                2: {bar_address, bar_writedata} = {12'h498, 32'd1};
                3: {bar_address, bar_writedata} = {12'h4a0, 32'd36};
                4: {bar_address, bar_writedata} = {12'h4a8, 32'hffff0aca};
                5: {bar_address, bar_writedata} = {12'h4d0, 32'd1};
                default: $fatal(1, "invalid BAR stimulus word");
            endcase
        end
        @(negedge core_clk);
        bar_write = 0;"""
    bench = replace(original, plan, burst)
    marker = '        $display("HAWKEYE_C2H_BAR_CDC_PASS'
    bench = replace(bench, marker, """        // Quarantine a staged BAR word before it can retire.
        bar_address = 12'h490;
        bar_writedata = 32'hbad0bad0;
        bar_write = 1;
        @(negedge core_clk);
        reset_n = 0;
        bar_write = 0;
        repeat (4) @(negedge core_clk);
        reset_n = 1;
        repeat (3) @(negedge core_clk);
        if (dut.cmd_host_base != 0 || dut.cmd_host_span != 0 || dma_busy || reserve_valid || release_valid)
            $fatal(1, "reset exposed previously captured descriptor data");
        $display("P4_C2H_DESCRIPTOR_BACK_TO_BACK_AND_RESET_PASS");
""" + marker)
    return replace(bench, "    initial begin\n        #10000;", """    int trace_cycle = 0;
    always @(posedge core_clk) begin
        trace_cycle++;
        if (reset_n)
            $display("P4_C2H_TRACE %0d %b %b %h %b %h %b %b %h", trace_cycle,
                     reserve_valid, reserve_bank, reserve_tag, release_valid, bar_readdata,
                     dma_busy, tx_issue, tx_issue ? {tx_sop, tx_eop, tx_empty, tx_tlp} : '0);
    end

    initial begin
        #10000;""")


def test(project, output, tool):
    change = sources(project)
    tools = run_path(str(LOADOUT / "tests/hevc-native-replay/replay.py"))
    executable = tools["resolve_tool"](tool)
    environment = tools["verilator_environment"](executable)
    output.mkdir()
    candidate = output / Path(TOP).name
    candidate.write_bytes(change[TOP])
    bench = output / BENCH.name
    bench.write_text(directed_bench())
    traces = {}
    for variant, module in (("control", project / TOP), ("captured", candidate)):
        directory = output / variant
        directory.mkdir()
        obj = directory / "obj"
        with (directory / "build.log").open("wb") as log:
            subprocess.run([executable, "--binary", "--timing", "--assert", "-j", "1", "-Wno-fatal",
                            "--top-module", BENCH.stem, "--Mdir", obj,
                            *(project / item for item in (FRAME, MEM, FIFO, C2H, CDC)), module, bench],
                           env=environment, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
        with (directory / "run.log").open("wb") as log:
            subprocess.run([obj / f"V{BENCH.stem}"], env=environment, stdout=log, stderr=subprocess.STDOUT,
                           check=True, timeout=30)
        trace = (directory / "run.log").read_text()
        if "P4_C2H_DESCRIPTOR_BACK_TO_BACK_AND_RESET_PASS" not in trace or "HAWKEYE_C2H_BAR_CDC_PASS" not in trace:
            raise ValueError(f"the {variant} P4 BAR regression did not cover capture and reset")
        traces[variant] = [line for line in trace.splitlines() if line.startswith("P4_C2H_TRACE ")]
    if not traces["control"] or traces["control"] != traces["captured"]:
        raise ValueError("the P4 C2H descriptor stage changed externally visible cycles or payload")
    result = {"scope": "P4 C2H BAR descriptor capture with consecutive writes, stale lease, ACK and reset",
              "physical_hardware": False, "routed_timing_measured": False, "parent_base_id": P4_BASE,
              "external_trace_cycles": len(traces["captured"]), "candidate_sha256": {TOP: digest(change[TOP])},
              "testbench_sha256": digest(bench.read_bytes())}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    test(args.project, args.output, args.verilator)
