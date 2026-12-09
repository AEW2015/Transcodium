#!/usr/bin/env python3
"""Compare 4dd C2H descriptor retirement on the existing gated BAR/DDR bench."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from stage_c2h_ar import HERE, checked_deck, digest, replace
from stage_c2h_descriptor_retire import BASE, CONTROL, TOP, descriptor_retire
from stage_response_cut import C2H
from test_c2h_burst_width import CDC, FIFO, MEM
from test_c2h_descriptor_capture import FRAME, LOADOUT
from test_c2h_reserve_boundary import miter_bench as reserve_miter


def directed_bench():
    bench = replace(reserve_miter(), "    c2h_reserve_candidate #(", "    c2h_retire_candidate #(")
    bench = replace(bench, "    wire gated_write = bar_write &&", """    logic has_eop = 1, packet_error = 0;
    wire gated_write = bar_write && has_eop && !packet_error &&""")
    marker = "    initial begin\n        repeat (6) @(negedge core_clk);"
    bench = replace(bench, marker, """    int stale_descriptor_checks = 0, first_idle_write_checks = 0;
    int rejected_ack_checks = 0, private_clear_returns = 0;

    task automatic immediate_write(input logic [11:0] address, input logic [31:0] value);
        bar_address = address;
        bar_writedata = value;
        bar_write = 1;
        @(negedge core_clk);
        bar_write = 0;
    endtask

    task automatic grant_first_cycle;
        if (!reserve_valid) $fatal(1, "GO did not open the reservation on its acceptance edge");
        reserve_ready = 1;
        @(negedge core_clk);
        reserve_ready = 0;
    endtask

    task automatic clean_without_rewrite(input bit reject_malformed_ack);
        int old_reads = reads;
        int old_posts = posts;
        if (!candidate.clear_descriptor || candidate.cmd_host_base == 0 || dut.cmd_host_base != 0)
            $fatal(1, "test missed the private stale-data edge after retirement");
        private_clear_returns++;
        // No idle bubble or address write before GO. Even an immediate
        // grant must submit cleared address and span, then report bad range.
        immediate_write(12'h4d0, 1);
        grant_first_cycle();
        if (candidate.cmd_host_base != 0 || candidate.cmd_host_span != 0)
            $fatal(1, "bare GO observed the prior descriptor");
        bar_address = 12'h4d8;
        wait (bar_readdata == 32'h107);
        if (reads != old_reads || posts != old_posts || release_valid)
            $fatal(1, "stale host address escaped to the DMA or was released early");
        stale_descriptor_checks++;
        if (reject_malformed_ack) begin
            has_eop = 0;
            write_word(12'h4e8, 1);
            has_eop = 1;
            if (release_valid || candidate.clear_descriptor) $fatal(1, "incomplete BAR packet was ACKed");
            rejected_ack_checks++;
            packet_error = 1;
            write_word(12'h4e8, 1);
            packet_error = 0;
            if (release_valid || candidate.clear_descriptor) $fatal(1, "errored BAR packet was ACKed");
            rejected_ack_checks++;
        end
        write_word(12'h4e8, 1);
        if (!release_valid || release_ok) $fatal(1, "bad descriptor did not return the owned lease on ACK");
        repeat (2) @(negedge core_clk);
        if (!release_valid) $fatal(1, "release changed while the CDC lease owner was stalled");
        release_ready = 1;
        @(negedge core_clk);
        release_ready = 0;
    endtask

""" + marker)
    marker = '        $display("C2H_RESERVE_BOUNDARY_PASS'
    return replace(bench, marker, """        // A rejected reservation can still leave a nonzero private descriptor.
        configure(30);
        repeat (34) @(negedge core_clk);
        expect_word(12'h4d8, 1, 32'h706);
        write_word(12'h4e8, 1);
        clean_without_rewrite(1);

        // Capture HOST_LO on the very first idle cycle after the CDC release.
        immediate_write(12'h490, 32'h0000_f000);
        @(negedge core_clk);
        if (candidate.cmd_host_base != 64'hf000 || candidate.cmd_host_span != 0)
            $fatal(1, "first idle write was lost after release");
        first_idle_write_checks++;
        write_word(12'h498, 1);
        write_word(12'h4a0, 36);
        write_word(12'h4a8, 32'hffff0aca);
        write_word(12'h4d0, 1);
        grant_first_cycle();
        wait (posts == 6);
        repeat (4) @(negedge core_clk);
        expect_word(12'h4d8, 1, 3);
        write_word(12'h4e8, 1);
        if (!release_valid || !release_ok) $fatal(1, "normal release changed ownership or timing");
        release_ready = 1;
        @(negedge core_clk);
        release_ready = 0;
        clean_without_rewrite(0);

        write_word(12'h490, 32'haa00_0020);
        write_word(12'h498, 7);
        write_word(12'h4a0, 128);
        write_word(12'h4b0, 2);
        write_word(12'h4d0, 1);
        expect_word(12'h4d8, 1, 32'h606);
        write_word(12'h4e8, 1);
        immediate_write(12'h490, 32'h89ab_cde0);
        @(negedge core_clk);
        if (candidate.cmd_host_base != 64'h0000_0000_89ab_cde0 || candidate.cmd_host_span != 0 ||
            dut.cmd_host_base != candidate.cmd_host_base || reserve_valid || release_valid || reads != 5 || posts != 6)
            $fatal(1, "first idle write retained a stale high half or span after failed admission");
        first_idle_write_checks++;
        $display("C2H_DESCRIPTOR_RETIRE_PASS compared_cycles=%0d stale_descriptor_checks=%0d first_idle_write_checks=%0d rejected_ack_checks=%0d private_clear_returns=%0d reads=%0d posted_tlps=%0d",
                 compared_cycles, stale_descriptor_checks, first_idle_write_checks, rejected_ack_checks,
                 private_clear_returns, reads, posts);
""" + marker)


def test(project, output, verilator):
    _, sources = checked_deck(project, BASE)
    changed = descriptor_retire(sources[TOP])
    helper = run_path(str(LOADOUT / "tests/hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](verilator)
    environment = helper["verilator_environment"](tool)
    output.mkdir()
    candidate = output / "c2h_retire_candidate.sv"
    candidate.write_text(replace(changed.decode(), "module hawkeye_dma_c2h_top #(", "module c2h_retire_candidate #("))
    bench = output / "hawkeye_dma_c2h_top_tb.sv"
    bench.write_text(directed_bench())
    obj = output / "obj"
    with (output / "build.log").open("wb") as stream:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "-Wno-fatal",
                        "--top-module", bench.stem, "--Mdir", obj,
                        *(project / item for item in (FRAME, MEM, FIFO, C2H, CDC, TOP)), candidate, bench],
                       env=environment, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=180)
    trace = output / "replay.log"
    with trace.open("wb") as stream:
        subprocess.run([obj / f"V{bench.stem}"], env=environment, stdout=stream, stderr=subprocess.STDOUT,
                       check=True, timeout=30)
    line, = re.findall(r"^C2H_DESCRIPTOR_RETIRE_PASS (.+)$", trace.read_text(), re.M)
    counts = {key: int(value) for key, value in re.findall(r"([a-z_]+)=(\d+)", line)}
    result = {"scope": "P4 registered private C2H address/span clear with exact BAR, lease, DDR and TX cycles",
              "base_id": BASE, "physical_hardware": False, "routed_timing_measured": False,
              "control_sha256": CONTROL, "candidate_sha256": digest(changed),
              "testbench_sha256": digest(bench.read_bytes()), "trace_sha256": digest(trace.read_bytes()),
              "bar_acceptance_latency_delta_cycles": 0, **counts}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    test(args.project.resolve(), args.output.resolve(), args.verilator)
