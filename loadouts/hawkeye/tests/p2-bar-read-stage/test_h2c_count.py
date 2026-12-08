#!/usr/bin/env python3
"""Replay the routed P2 H2C leaf and its counter cut through the exact native TX."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
import shutil
import subprocess

from stage_h2c_count import BENCH_SHA, H2C, H2C_SHA, P2_BASE, TX, TX_SHA, candidate, checked_candidate, digest
from stage_joined import replay
from stage_leaf import replace


HERE = Path(__file__).resolve().parent
BENCH = HERE.parent / "hevc-native-replay/directed/h2c_drop_tb.sv"
MEMORY = ("rtl/support/hawkeye_mem_pkg.sv", "prepared/emif/hawkeye_emif_batch.sv",
          "prepared/emif/hawkeye_emif_bridge.sv", "prepared/emif/hawkeye_emif_command_mux.sv",
          "prepared/emif/hawkeye_emif_read_window.sv")

NATIVE_TX = """    logic hip_tx_ready = 0, c2h_valid = 0;
    logic c2h_issue, ref_c2h_issue, ref_read_issue, ref_read_data_offer;
    logic tx_valid, tx_sop, tx_eop, ref_tx_valid, ref_tx_sop, ref_tx_eop;
    logic [1:0] tx_empty, ref_tx_empty;
    logic [255:0] tx_tlp, ref_tx_tlp;
    logic drop_on_header = 0, drop_on_body = 0;
    int issued_requests = 0, issued_competitors = 0, shape_discarded = 0, pre_issue_revocations = 0;

    hawkeye_dma_native_tx #(.USE_RAW_PRIORITY(1'b1)) tx (
        .clk, .reset_n, .link_ready(link_up), .hip_tx_ready,
        .legacy_valid(1'b0), .legacy_sop(1'b0), .legacy_eop(1'b0), .legacy_data_start(1'b0),
        .legacy_empty(2'd0), .legacy_tlp(256'd0), .legacy_issue(),
        .h2c_valid(read_valid), .h2c_data_offer(read_data_offer), .h2c_tlp(read_tlp), .h2c_issue(read_issue),
        .c2h_valid, .c2h_sop(1'b1), .c2h_eop(1'b1), .c2h_data_offer(c2h_valid),
        .c2h_empty(2'd0), .c2h_tlp(256'hfeedbeef), .c2h_issue,
        .hip_tx_valid(tx_valid), .hip_tx_sop(tx_sop), .hip_tx_eop(tx_eop),
        .hip_tx_empty(tx_empty), .hip_tx_tlp(tx_tlp)
    );

    hawkeye_dma_native_tx #(.USE_RAW_PRIORITY(1'b1)) ref_tx (
        .clk, .reset_n, .link_ready(link_up), .hip_tx_ready,
        .legacy_valid(1'b0), .legacy_sop(1'b0), .legacy_eop(1'b0), .legacy_data_start(1'b0),
        .legacy_empty(2'd0), .legacy_tlp(256'd0), .legacy_issue(),
        .h2c_valid(ref_read_valid), .h2c_data_offer(ref_read_data_offer), .h2c_tlp(ref_read_tlp),
        .h2c_issue(ref_read_issue),
        .c2h_valid, .c2h_sop(1'b1), .c2h_eop(1'b1), .c2h_data_offer(c2h_valid),
        .c2h_empty(2'd0), .c2h_tlp(256'hfeedbeef), .c2h_issue(ref_c2h_issue),
        .hip_tx_valid(ref_tx_valid), .hip_tx_sop(ref_tx_sop), .hip_tx_eop(ref_tx_eop),
        .hip_tx_empty(ref_tx_empty), .hip_tx_tlp(ref_tx_tlp)
    );

    always @(posedge clk) if (reset_n) begin
        if ({read_issue, c2h_issue, read_data_offer, tx_valid} !==
            {ref_read_issue, ref_c2h_issue, ref_read_data_offer, ref_tx_valid})
            $fatal(1, "P2 issue cycle or producer choice differs");
        if (tx_valid && {tx_sop, tx_eop, tx_empty, tx_tlp} !== {ref_tx_sop, ref_tx_eop, ref_tx_empty, ref_tx_tlp})
            $fatal(1, "P2 issued TLP fields or payload differ");
        if (dut.state == 3'd3 && {dut.received_halves, dut.packet_halves} !==
                                   {ref_dma.received_halves, ref_dma.packet_halves})
            $fatal(1, "P2 live completion accounting differs");
        if (read_issue) begin
            issued_requests <= issued_requests + 1;
            $display("P2_H2C_REQUEST cycle=%0d address=%016h bytes=%0d", clocks,
                     {read_tlp[95:64], read_tlp[127:96]}, int'(read_tlp[9:0]) * 4);
        end
        if (c2h_issue) issued_competitors <= issued_competitors + 1;
        if (dut.count_header && !dut.receive_header || dut.count_body && !dut.receive_body)
            shape_discarded <= shape_discarded + 1;
    end

"""

ACTUAL_ISSUE = """        c2h_valid = (issued_requests % 2) != 0;
        hip_tx_ready = 1;
        accepted = 0;
        do begin
            @(posedge clk);
            accepted = accepted || read_issue;
            contender_accepted = c2h_issue;
            @(negedge clk);
            if (contender_accepted) c2h_valid = 0;
        end while (!accepted || c2h_valid);
        hip_tx_ready = 0;"""

ABORT_CASES = """        submit(64'h100002000, 32, 32, 0);
        wait (read_valid);
        @(negedge clk);
        hip_tx_ready = 1;
        wait (read_issue);
        @(negedge clk);
        config_valid = 0;
        #1;
        if (read_issue || read_valid || read_data_offer || tx_valid)
            $fatal(1, "config loss failed to revoke a ready unissued read");
        @(negedge clk);
        hip_tx_ready = 0;
        if (tx_valid) $fatal(1, "revoked request reached the HIP");
        receive_done(2, 0, 0);
        pre_issue_revocations = pre_issue_revocations + 1;
        config_valid = 1;

        reset();
        submit(64'h100002000, 32, 32, 0);
        issue(64'h100002000, 32);
        drop_on_header = 1;
        complete_tlp(0, 32, 32, 0, 8'h1e, 0);
        receive_done(2, 0, 1);
        drop_on_header = 0;
        config_valid = 1;

        reset();
        submit(64'h100002000, 64, 64, 0);
        issue(64'h100002000, 64);
        drop_on_body = 1;
        complete_tlp(0, 64, 64, 0, 8'h1e, 0);
        receive_done(2, 0, 1);
        drop_on_body = 0;
        requester_id = 16'h0200;
        reset();
"""


def make_bench():
    data = BENCH.read_bytes()
    if digest(data) != BENCH_SHA:
        raise ValueError("expected the exact H2C link-drop regression source")
    source = replace(data.decode(), "logic read_valid, read_data_offer, read_issue = 0;",
                     "logic read_valid, read_data_offer, read_issue;")
    source = replace(source, ".read_valid(ref_read_valid), .read_issue, .read_tlp(ref_read_tlp),",
                     ".read_valid(ref_read_valid), .read_data_offer(ref_read_data_offer),\n"
                     "        .read_issue(ref_read_issue), .read_tlp(ref_read_tlp),")
    source = replace(source, "    logic amm_read, amm_write, amm_ready, amm_readdatavalid;",
                     NATIVE_TX + "    logic amm_read, amm_write, amm_ready, amm_readdatavalid;")
    source = replace(source, "H2C V4/V5 command, response or data differs", "P2 H2C command, response or data differs")
    source = replace(source, "    task automatic issue(input logic [63:0] address, input int bytes);\n",
                     "    task automatic issue(input logic [63:0] address, input int bytes);\n"
                     "        bit accepted, contender_accepted;\n")
    source = replace(source, "        read_issue = 1;\n        @(negedge clk);\n        read_issue = 0;", ACTUAL_ISSUE)
    source = replace(source, "        consumed = 16;", "        if (drop_on_header) config_valid = 0;\n        consumed = 16;")
    source = replace(source, "            rx_sop = 0;\n            lanes =", "            rx_sop = 0;\n"
                     "            if (drop_on_body) requester_id = 16'h0201;\n            lanes =")
    source = replace(source, "        pcie_delay = 150;", ABORT_CASES + "        pcie_delay = 150;")
    return replace(source, '        $display("H2C_V5_CYCLE_EXACT_PASS cycles=%0d link_drop=admission_and_outstanding", clocks);',
                   '        $display("P2_H2C_COUNT_PASS cycles=%0d issues=%0d competitor=%0d discarded=%0d revoked=%0d",\n'
                   '                 clocks, issued_requests, issued_competitors, shape_discarded, pre_issue_revocations);')


def run(project, output, verilator):
    preparation = json.loads((project / "preparation.json").read_text())
    if (preparation["expected_base_id"], preparation["boot_persona_id"]) != (P2_BASE, 2):
        raise ValueError("expected the exact 0d7d P2 source project")
    source_hashes = {name: digest((project / name).read_bytes()) for name in (H2C, TX, *MEMORY)}
    if (source_hashes[H2C] != H2C_SHA or source_hashes[TX] != TX_SHA or
            any(preparation["direct_files"][name] != value for name, value in source_hashes.items())):
        raise ValueError("P2 leaf test inputs differ from the prepared project")

    original = (project / H2C).read_bytes()
    transformed = candidate(original)
    output.mkdir(parents=True)
    testbench = output / BENCH.name
    testbench.write_text(make_bench())
    control = output / "hawkeye_dma_h2c_previous.sv"
    control.write_text(replace(original.decode(), "module hawkeye_dma_h2c #(", "module hawkeye_dma_h2c_previous #("))
    changed = output / Path(H2C).name
    changed.write_bytes(transformed)
    environment = replay.verilator_environment(verilator)
    obj = output / "obj"
    with (output / "build.log").open("w") as log:
        subprocess.run([verilator, "--binary", "--timing", "--assert", "-Wno-fatal", "--unroll-count", "512", "-j", "1",
                        "--top-module", "hawkeye_dma_h2c_tb", "--Mdir", obj, *[project / name for name in MEMORY],
                        project / TX, control, changed, testbench],
                       env=environment, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=300)
    with (output / "run.log").open("w") as log:
        subprocess.run([obj / "Vhawkeye_dma_h2c_tb"], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=45)
    log = (output / "run.log").read_text()
    matches = re.findall(r"^P2_H2C_COUNT_PASS cycles=(\d+) issues=(\d+) competitor=(\d+) discarded=(\d+) revoked=(\d+)$", log, re.M)
    trace = re.findall(r"^P2_H2C_REQUEST cycle=(\d+) address=([0-9a-f]{16}) bytes=(\d+)$", log, re.M)
    cadence = re.findall(r"^H2C_MODEL bytes=4096 cycles=(\d+) period_ns=4 ", log, re.M)
    if len(matches) != 1 or len(cadence) != 1:
        raise ValueError("the P2 H2C directed and pacing replay did not finish")
    cycles, issued, competitors, discarded, revoked = map(int, matches[0])
    issue_cycles = [int(event[0]) for event in trace]
    if len(trace) != issued or any(start >= end for start, end in zip(issue_cycles, issue_cycles[1:])):
        raise ValueError("P2 H2C issued request trace extent or order changed")
    if {int(event[2]) for event in trace} != {32, 64, 96, 128}:
        raise ValueError("the exact request widths up to the 128-byte limit were not exercised")
    receipt = {"schema": 1, "scope": "actual P2 TX issue and H2C counters with matched control and candidate",
               "base_id": P2_BASE, "physical_hardware": False, "clock_by_clock_exact": True,
               "h2c_sha256": H2C_SHA, "tx_sha256": TX_SHA, "bench_sha256": BENCH_SHA,
               "candidate_sha256": digest(transformed), "driver_sha256": digest(Path(__file__).read_bytes()),
               "rtl_bench_sha256": digest(testbench.read_bytes()), "project_leaf_sha256": source_hashes,
               "cycles_checked": cycles, "issued_requests": issued, "issued_competitor_beats": competitors,
               "shape_discarded": discarded, "pre_issue_revocations": revoked, "pacing_model_cycles": int(cadence[0]),
               "issue_trace_sha256": digest(json.dumps(trace, separators=(",", ":")).encode())}
    result = output / "result.json"
    result.write_text(json.dumps(receipt, indent=2) + "\n")
    checked_candidate(original, result)
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="staged or fitted exact P2 project")
    parser.add_argument("output", type=Path, help="fresh directed test directory")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    tool = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    print(run(args.project.resolve(), args.output.resolve(), tool))
