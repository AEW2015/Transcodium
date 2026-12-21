#!/usr/bin/env python3
"""Compare a separate C2H reservation register to the exact fitted control."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from stage_c2h_ar import checked_deck, digest, replace
from stage_c2h_reserve_boundary import BASE, CONTROL, TOP, reserve_boundary
from stage_response_cut import C2H
from test_c2h_burst_width import CDC, FIFO, MEM
from test_c2h_descriptor_capture import FRAME, LOADOUT, directed_bench


def miter_bench():
    bench = directed_bench()
    original = '    hawkeye_dma_c2h_top #(.DUAL_SLOT(1\'b1), .RESERVE_TIMEOUT(32)) dut (.memory_reset_n({2{reset_n}}), .tx_offer(), .*);'
    bench = replace(bench, original, """    wire gated_write = bar_write && (bar_address[11] || (bar_address >= 12'h400 && bar_address < 12'h500)) &&
                       reset_n && link_up && config_valid;
    logic hold_return = 0, fault_read = 0, reply_pending = 0;
    wire control_tx_offer;
    wire reserve_cmp, reserve_bank_cmp, release_cmp, release_ok_cmp, selected_cmp, busy_cmp;
    frame_tag_t reserve_tag_cmp;
    wire [31:0] bar_cmp;
    wire tx_valid_cmp, tx_sop_cmp, tx_eop_cmp, tx_offer_cmp;
    wire [1:0] tx_empty_cmp;
    wire [255:0] tx_tlp_cmp;
    wire mem_request_t request_cmp [2];
    int compared_cycles = 0, reservation_stalled_cycles = 0;
    int asynchronous_cancels = 0, quarantine_cases = 0;

    hawkeye_dma_c2h_top #(.DUAL_SLOT(1'b1), .RESERVE_TIMEOUT(32)) dut (
        .memory_reset_n({2{reset_n}}), .bar_write(gated_write), .tx_offer(control_tx_offer), .*
    );
    c2h_reserve_candidate #(.DUAL_SLOT(1'b1), .RESERVE_TIMEOUT(32)) candidate (
        .core_clk, .reset_n, .link_up, .bus_master, .config_valid, .memory_clk, .memory_reset_n({2{reset_n}}),
        .requester_id, .bar_address, .bar_write(gated_write), .bar_writedata, .bar_readdata(bar_cmp),
        .bar_selected(selected_cmp), .dma_busy(busy_cmp), .reserve_valid(reserve_cmp), .reserve_bank(reserve_bank_cmp),
        .reserve_tag(reserve_tag_cmp), .reserve_ready, .reserve_slot, .reserve_length,
        .release_valid(release_cmp), .release_ok(release_ok_cmp), .release_ready,
        .tx_valid(tx_valid_cmp), .tx_sop(tx_sop_cmp), .tx_eop(tx_eop_cmp), .tx_offer(tx_offer_cmp),
        .tx_issue, .tx_empty(tx_empty_cmp), .tx_tlp(tx_tlp_cmp), .bank_request(request_cmp), .bank_response
    );
    always @(posedge bank_a_clk or posedge bank_b_clk) begin
        if (bank_request[0] !== request_cmp[0] || bank_request[1] !== request_cmp[1])
            $fatal(1, "reservation changed asynchronous memory requests");
    end
    always @(posedge core_clk) begin
        if ({bar_readdata, bar_selected, dma_busy, reserve_valid, reserve_bank, reserve_tag,
             release_valid, release_ok, tx_valid, tx_sop, tx_eop, control_tx_offer, tx_empty, tx_tlp} !==
            {bar_cmp, selected_cmp, busy_cmp, reserve_cmp, reserve_bank_cmp, reserve_tag_cmp,
             release_cmp, release_ok_cmp, tx_valid_cmp, tx_sop_cmp, tx_eop_cmp, tx_offer_cmp, tx_empty_cmp, tx_tlp_cmp})
            $fatal(1, "reservation changed observable BAR, lease or TX outputs on cycle %0d", compared_cycles);
        compared_cycles++;
        if (reset_n && reserve_valid && !reserve_ready) reservation_stalled_cycles++;
    end""")
    bench = replace(bench, "        if (!reset_n) b_reply <= '0;\n        else begin", """        if (!reset_n) begin
            b_reply <= '0;
            reply_pending <= 0;
        end else begin""")
    bench = replace(bench, "                b_reply.rresp <= 0;", "                b_reply.rresp <= fault_read ? 2'b10 : 2'b00;")
    bench = replace(bench, "                b_reply.rvalid <= 1;\n                reads <= reads + 1;",
                    "                b_reply.rvalid <= !hold_return;\n                reply_pending <= hold_return;\n                reads <= reads + 1;")
    bench = replace(bench, "            end else if (bank_b.rready) b_reply.rvalid <= 0;", """            end else if (reply_pending && !hold_return) begin
                b_reply.rvalid <= 1;
                reply_pending <= 0;
            end else if (bank_b.rready) b_reply.rvalid <= 0;""")
    bench = replace(bench, "            case (posts)", "            case (posts & 1)")
    bench = replace(bench, "    initial begin\n        repeat (6)", """    task automatic cancel_and_recover;
        // Keep a stale grant and release visible through recovery without acquiring a lease.
        #0.5;
        link_up = 0;
        reset_n = 0;
        reserve_ready = 1;
        release_ready = 1;
        repeat (5) @(negedge core_clk);
        reset_n = 1;
        link_up = 1;
        repeat (4) @(negedge core_clk);
        if (dma_busy || reserve_valid || release_valid || tx_valid || dut.cmd_host_base != 0 || dut.cmd_host_span != 0)
            $fatal(1, "reset exposed stale ownership or descriptor data");
        reserve_ready = 0;
        release_ready = 0;
    endtask

    initial begin
        repeat (6)""")
    marker = '        $display("HAWKEYE_C2H_BAR_CDC_PASS'
    return replace(bench, marker, """        release_ready = 0;
        config_valid = 0;
        write_word(12'h4d0, 1);
        if (dma_busy || reserve_valid) $fatal(1, "an upstream gated write was admitted");
        config_valid = 1;

        configure(20);
        if (!reserve_valid) $fatal(1, "GO did not open reservation on the same edge");
        write_word(12'h4e8, 1);
        write_word(12'h4b0, 2);
        write_word(12'h4d0, 1);
        if (!reserve_valid || reserve_tag != {32'd7, 32'd20, 32'd45} || !reserve_bank || reads != 1 || posts != 2)
            $fatal(1, "ungranted descriptor was replaced or ACKed");
        cancel_and_recover();
        asynchronous_cancels++;

        fault_read = 1;
        configure(21);
        reserve_ready = 1;
        @(negedge core_clk);
        reserve_ready = 0;
        bar_address = 12'h4d8;
        wait (bar_readdata == 32'h50f);
        write_word(12'h4e8, 1);
        write_word(12'h4d0, 1);
        expect_word(12'h4d8, 1, 32'h50f);
        if (release_valid || reserve_valid || reads != 2 || posts != 2)
            $fatal(1, "quarantined descriptor was retired or published");
        quarantine_cases++;
        cancel_and_recover();
        fault_read = 0;

        hold_return = 1;
        configure(22);
        reserve_ready = 1;
        @(negedge core_clk);
        reserve_ready = 0;
        wait (reply_pending);
        if (!dma_busy || reserve_valid || release_valid || reads != 3 || posts != 2)
            $fatal(1, "return was not outstanding at the reset boundary");
        cancel_and_recover();
        asynchronous_cancels++;
        hold_return = 0;

        configure(23);
        repeat (32) @(negedge core_clk);
        if (!reserve_valid) $fatal(1, "reservation expired before the last valid grant cycle");
        reserve_ready = 1;
        @(negedge core_clk);
        reserve_ready = 0;
        wait (posts == 4);
        repeat (4) @(negedge core_clk);
        expect_word(12'h4d8, 1, 3);
        if (reads != 4 || release_valid) $fatal(1, "same-edge expiry grant failed or released early");
        write_word(12'h4e8, 1);
        if (!release_valid) $fatal(1, "host ACK gained a cycle");
        release_ready = 1;
        @(negedge core_clk);
        release_ready = 0;

        write_word(12'h4b0, 2);
        write_word(12'h4d0, 2);
        expect_word(12'h4d8, 1, 0);
        write_word(12'h4d0, 1);
        expect_word(12'h4d8, 1, 32'h606);
        if (reserve_valid || release_valid || reads != 4 || posts != 4)
            $fatal(1, "invalid target began a reservation");
        write_word(12'h4e8, 1);
        expect_word(12'h4d8, 1, 0);
        $display("C2H_RESERVE_BOUNDARY_PASS compared_cycles=%0d reservation_stalled_cycles=%0d asynchronous_cancels=%0d quarantine_cases=%0d reads=%0d posted_tlps=%0d",
                 compared_cycles, reservation_stalled_cycles, asynchronous_cancels, quarantine_cases, reads, posts);
""" + marker)


def test(project, output, verilator):
    _, sources = checked_deck(project, BASE)
    candidate = reserve_boundary(sources[TOP])
    helper = run_path(str(LOADOUT / "tests/hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](verilator)
    environment = helper["verilator_environment"](tool)
    output.mkdir()
    changed = output / "reserve_candidate.sv"
    changed.write_text(replace(candidate.decode(), "module hawkeye_dma_c2h_top #(", "module c2h_reserve_candidate #("))
    bench = output / "hawkeye_dma_c2h_top_tb.sv"
    bench.write_text(miter_bench())
    obj = output / "obj"
    with (output / "build.log").open("wb") as stream:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "-Wno-fatal",
                        "--top-module", bench.stem, "--Mdir", obj,
                        *(project / item for item in (FRAME, MEM, FIFO, C2H, CDC, TOP)), changed, bench],
                       env=environment, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=180)
    trace = output / "replay.log"
    with trace.open("wb") as stream:
        subprocess.run([obj / f"V{bench.stem}"], env=environment, stdout=stream, stderr=subprocess.STDOUT,
                       check=True, timeout=30)
    line, = re.findall(r"^C2H_RESERVE_BOUNDARY_PASS (.+)$", trace.read_text(), re.M)
    counts = {key: int(value) for key, value in re.findall(r"([a-z_]+)=(\d+)", line)}
    result = {"scope": "P4 C2H independent pending reservation with exact BAR, memory, release, and TX cycles",
              "base_id": BASE, "physical_hardware": False, "routed_timing_measured": False,
              "control_sha256": CONTROL, "candidate_sha256": digest(candidate),
              "testbench_sha256": digest(bench.read_bytes()), "trace_sha256": digest(trace.read_bytes()),
              "reservation_acceptance_latency_delta_cycles": 0, **counts}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    test(args.project.resolve(), args.output.resolve(), args.verilator)
