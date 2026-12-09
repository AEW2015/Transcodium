#!/usr/bin/env python3
"""Check exact read-window publication cycles on both native EMIF widths."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from stage_read_window_storage import BASE, CONTROL_SHA, HERE, READ_WINDOW, private_storage
from stage_transport_timing import digest, replace


LOADOUT = HERE.parents[2]
BENCH = LOADOUT / "transcoder/shell/hawkeye_emif_read_window_tb.sv"


def miter_bench():
    bench = BENCH.read_text()
    anchor = "                               .RANGE_SIZE(512), .DEPTH(8)) dut (.*);"
    bench = replace(bench, anchor, """                               .RANGE_SIZE(512), .DEPTH(16)) dut (.*);

    wire idle_cmp, arready_cmp, rvalid_cmp, rlast_cmp, amm_read_cmp;
    wire [6:0] rid_cmp;
    wire [1:0] rresp_cmp;
    wire [255:0] rdata_cmp;
    wire [4:0] amm_address_cmp;
    read_window_storage_candidate #(.MEM_WIDTH(MEM_WIDTH), .MEM_ADDR_WIDTH(5), .BANK_BASE(BASE),
                                     .RANGE_SIZE(512), .DEPTH(16)) candidate (
        .clk, .reset_n, .calibrated, .idle(idle_cmp), .arvalid, .arready(arready_cmp), .araddr, .arlen, .arid,
        .rvalid(rvalid_cmp), .rready, .rlast(rlast_cmp), .rresp(rresp_cmp), .rid(rid_cmp), .rdata(rdata_cmp),
        .amm_read(amm_read_cmp), .amm_address(amm_address_cmp), .amm_ready, .amm_readdatavalid, .amm_readdata
    );
    logic hold_returns = 0, inject_stray = 0, refill_phase = 0;
    int compared_cycles = 0, full_depth = 0, refills = 0, output_stalls = 0, stray_returns = 0, reset_canceled = 0;
    always @(posedge clk) begin
        if ({idle, arready, rvalid, rlast, rresp, rid, rdata, amm_read, amm_address} !==
            {idle_cmp, arready_cmp, rvalid_cmp, rlast_cmp, rresp_cmp, rid_cmp, rdata_cmp, amm_read_cmp, amm_address_cmp})
            $fatal(1, "read-window interface differs at width=%0d cycle=%0d", MEM_WIDTH, compared_cycles);
        compared_cycles++;
        if (reset_n && rvalid && !rready) output_stalls++;
        if (reset_n && int'(dut.reserved_count) > full_depth) full_depth = int'(dut.reserved_count);
        if (reset_n && refill_phase && amm_read && amm_ready) refills++;
        if (reset_n && amm_readdatavalid && dut.return_count == 0) stray_returns++;
    end""")
    bench = replace(bench, "    int delivery[20];\n    logic [4:0] expected_address[20];",
                    "    int delivery[80];\n    logic [4:0] expected_address[80];")
    bench = replace(bench, "        if (prev_stall && (!amm_read || amm_address !== stalled_address))", """        if (!reset_n) begin
            prev_stall <= 0;
            returned <= received;
            amm_readdatavalid <= 0;
        end else begin
        if (prev_stall && (!amm_read || amm_address !== stalled_address))""")
    bench = replace(bench, """        amm_readdatavalid <= 0;
        if (returned < received && delivery[returned] == clock_number) begin""", """        amm_readdatavalid <= inject_stray;
        amm_readdata <= {(MEM_WIDTH/32){32'h8bad_3100 ^ 32'(clock_number)}};
        if (!hold_returns && returned < received && delivery[returned] == clock_number) begin""")
    bench = replace(bench, "            maximum_pending <= received - returned;\n    end",
                    "            maximum_pending <= received - returned;\n        end\n    end")
    marker = '        $display("HAWKEYE_EMIF_READ_WINDOW_PASS'
    return replace(bench, marker, """        // Fill all 16 slots with downstream stalled. Valid from a stale
        // native request at zero credit must never overwrite the visible head.
        submit(BASE, 15, 7'd5);
        wait (returned == 24 && rvalid && dut.return_count == 0);
        @(negedge clk);
        inject_stray = 1;
        repeat (4) @(negedge clk);
        inject_stray = 0;
        if (rdata !== pattern(0) || !rvalid || rid != 7'd5 || int'(dut.reserved_count) != 16)
            $fatal(1, "stray return changed the stalled first response");
        refill_phase = 1;
        submit(BASE + 64'd32, 7, 7'd6);
        repeat (3) @(negedge clk);
        if (amm_read || received != 24) $fatal(1, "full window overcommitted response storage");
        for (int i = 0; i < 16; i++) retire(7'd5, i == 15, 0, i);
        refill_phase = 0;
        for (int i = 0; i < 8; i++) retire(7'd6, i == 7, 0, i + 1);
        if (!idle || received != 32 || returned != 32) $fatal(1, "refilled window did not drain");

        // Cancel a genuine native return debt and then drive late stray data.
        hold_returns = 1;
        submit(BASE + 64'd64, 3, 7'd7);
        wait (received >= 34);
        @(negedge clk);
        reset_canceled = received - returned;
        #0.25;
        reset_n = 0;
        repeat (4) @(negedge clk);
        reset_n = 1;
        hold_returns = 0;
        inject_stray = 1;
        repeat (4) @(negedge clk);
        inject_stray = 0;
        if (!idle || rvalid || amm_read) $fatal(1, "canceled return debt escaped reset");
        submit(BASE + 64'd96, 3, 7'd8);
        for (int i = 0; i < 4; i++) retire(7'd8, i == 3, 0, i + 3);
        if (!idle || full_depth != 16 || refills != 8 || stray_returns != 8 || reset_canceled < 2 || output_stalls < 50)
            $fatal(1, "incomplete stall, refill, stray or reset evidence");
        $display("READ_WINDOW_STORAGE_PASS width=%0d compared_cycles=%0d full_depth=%0d refills=%0d output_stalls=%0d stray_returns=%0d reset_canceled=%0d",
                 MEM_WIDTH, compared_cycles, full_depth, refills, output_stalls, stray_returns, reset_canceled);
""" + marker)


def test(project, output, verilator):
    verify = run_path(str(HERE.parent / "audit_timing.py"))["verify_sources"]
    if verify(project, "p1") != BASE:
        raise ValueError("expected the exact fitted a43436 P1 source deck")
    original = project / READ_WINDOW
    changed = private_storage(original.read_bytes())
    helper = run_path(str(LOADOUT / "tests/hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](verilator)
    environment = helper["verilator_environment"](tool)
    output.mkdir()
    candidate = output / "read_window_candidate.sv"
    candidate.write_text(replace(changed.decode(), "module hawkeye_emif_read_window #(", "module read_window_storage_candidate #("))
    bench = output / BENCH.name
    bench.write_text(miter_bench())
    obj = output / "obj"
    with (output / "build.log").open("wb") as stream:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "-Wno-fatal",
                        "--top-module", bench.stem, "--Mdir", obj, original, candidate, bench],
                       env=environment, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=180)
    transcript = output / "replay.log"
    with transcript.open("wb") as stream:
        subprocess.run([obj / f"V{bench.stem}"], env=environment, stdout=stream, stderr=subprocess.STDOUT,
                       check=True, timeout=30)
    widths = {}
    for line in re.findall(r"^READ_WINDOW_STORAGE_PASS (.+)$", transcript.read_text(), re.M):
        row = {key: int(value) for key, value in re.findall(r"([a-z_]+)=(\d+)", line)}
        widths[str(row.pop("width"))] = row
    if set(widths) != {"256", "512"}:
        raise ValueError("both native memory widths must pass the cycle miter")
    result = {"scope": "P1 ordered native read-window data storage with identical externally visible cycles",
              "base_id": BASE, "physical_hardware": False, "routed_timing_measured": False,
              "control_sha256": CONTROL_SHA, "candidate_sha256": digest(changed),
              "bench_sha256": digest(bench.read_bytes()), "transcript_sha256": digest(transcript.read_bytes()),
              "published_latency_delta_cycles": 0, "widths": widths}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    test(args.project.resolve(), args.output.resolve(), args.verilator)
