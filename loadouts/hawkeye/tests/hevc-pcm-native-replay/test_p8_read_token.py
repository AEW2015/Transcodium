#!/usr/bin/env python3
"""Check P8 direct read return timing and quarantine against the routed leaf."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess

from stage_p8_read_token import (ARBITER, ARBITER_SHA, BASE, MEMORY, MEMORY_SHA, P4_BENCH_SHA,
                                 candidate, checked_candidate, digest, replace)


HERE = Path(__file__).resolve().parent
BENCH = HERE.parent / "prores-lt-functional/p4-address/read_token_tb.sv"
TOP = "hawkeye_prores_av1_fit.sv"
TOP_SHA = "48d94399f5d29478659a2da5ba2a187f8c5efadf263b46a0661a92f5a038a905"

POST_WRITE = """    task automatic post_write_pair(input bit upload, input logic [6:0] id);
        if (upload) begin
            upload_request.awid = id;
            upload_request.wvalid = 1;
            memory_response.awready = 0;
            #1;
            if (!memory_request.wvalid || memory_request.awvalid || !upload_response.wready)
                $fatal(1, "expected upload W before AW");
            step();
            upload_request.wvalid = 0;
            upload_request.awvalid = 1;
            memory_response.awready = 1;
            #1;
            if (!memory_request.awvalid || memory_request.awid != 1 || !upload_response.awready)
                $fatal(1, "upload AW lost its W owner");
            step();
            upload_request.awvalid = 0;
        end else begin
            base_request.awid = id;
            base_request.awvalid = 1;
            memory_response.wready = 0;
            #1;
            if (!memory_request.awvalid || memory_request.awid != 0 || !base_response.awready)
                $fatal(1, "expected Base AW before W");
            step();
            base_request.awvalid = 0;
            base_request.wvalid = 1;
            memory_response.wready = 1;
            #1;
            if (!memory_request.wvalid || !base_response.wready)
                $fatal(1, "Base W lost its AW owner");
            step();
            base_request.wvalid = 0;
        end
    endtask

"""

CONCURRENT = """        // Force replacement of the only token for each owner.
        issue(0, 7'h10, 0);
        burst(0, 7'h10, 0, 1, 7'h31, 1);
        burst(0, 7'h31, 1, 0, 0, 0);
        issue(1, 7'h11, 0);
        burst(1, 7'h11, 0, 1, 7'h32, 1);
        burst(1, 7'h32, 1, 0, 0, 0);

        // Stall independently, retire a healthy read and Base B together,
        // then quarantine a malformed next read while retiring a valid upload B.
        issue(1, 7'h55, 1);
        post_write_pair(0, 7'h23);
        post_write_pair(1, 7'h34);
        start_r(7'd1, 0);
        memory_response.bvalid = 1;
        memory_response.bid = 0;
        memory_response.bresp = 2'd2;
        download_request.rready = 0;
        #1;
        check_download(7'h55, 0);
        if (!base_response.bvalid || base_response.bid != 7'h23 || base_response.bresp != 2'd2 ||
            memory_request.rready || memory_request.bready)
            $fatal(1, "owned read and Base B changed while stalled");
        step();
        base_request.bready = 1;
        download_request.rready = 1;
        #1;
        if (!memory_request.rready || !memory_request.bready || protocol_fault)
            $fatal(1, "legal concurrent read and Base B did not retire");
        step();
        beats++;
        concurrent_read_write_returns++;

        start_r(7'd1, 0); // The remaining DMA beat must assert RLAST.
        memory_response.bid = 1;
        memory_response.bresp = 2'd0;
        upload_request.bready = 1;
        start_ar(0, 7'h30, 0);
        #1;
        if (memory_request.rready || memory_request.arvalid || download_response.rvalid ||
            !memory_request.bready || !upload_response.bvalid || upload_response.bid != 7'h34 || protocol_fault)
            $fatal(1, "malformed R failed to suppress new work or blocked the already-owned upload B");
        step();
        if (!protocol_fault) $fatal(1, "R fault concurrent with B did not stick");
        faults++;
        concurrent_read_write_returns++;
        restart();

"""


def p8_bench():
    original = BENCH.read_bytes()
    if digest(original) != P4_BENCH_SHA:
        raise ValueError("the checked P4 read-token regression source changed")
    source = original.decode()
    for old, new in (
        ("wire idle, protocol_fault, base_read_empty;", "wire idle, protocol_fault;"),
        ("wire reference_idle, reference_fault, reference_empty;", "wire reference_idle, reference_fault;"),
        (".idle(reference_idle), .protocol_fault(reference_fault), .base_read_empty(reference_empty)",
         ".idle(reference_idle), .protocol_fault(reference_fault)"),
        ("idle, protocol_fault, base_read_empty}", "idle, protocol_fault}"),
        ("reference_fault, reference_empty}", "reference_fault}"),
        ("int compared_cycles = 0, issued = 0, beats = 0, faults = 0, replacements = 0;",
         "int compared_cycles = 0, issued = 0, beats = 0, faults = 0, replacements = 0;\n"
         "    int concurrent_read_write_returns = 0;"),
        ("    task automatic burst(input bit native_client,", POST_WRITE + "    task automatic burst(input bit native_client,"),
        ("                download_request.rready = 0;\n                #1;\n                check_download(id, i == length);",
         "                if (native_client) download_request.rready = 0;\n"
         "                else base_request.rready = 0;\n"
         "                #1;\n                if (native_client) check_download(id, i == length);"),
        ("                download_request.rready = 1;", "                if (native_client) download_request.rready = 1;\n"
         "                else base_request.rready = 1;"),
        ("            if (native_client) check_download(id, i == length);\n            if (replace_head",
         """            if (native_client) check_download(id, i == length);
            else if (!base_response.rvalid || base_response.rid != id || base_response.rlast != (i == length) ||
                     base_response.rdata != memory_response.rdata || base_response.rresp != memory_response.rresp)
                $fatal(1, "Base read lost its original ID, status, payload or burst length");
            if (replace_head"""),
        ("burst(0, 7'(slot + 20), slot % 3, slot == 0, 7'h3f, 0);",
         "burst(0, 7'(slot + 20), slot % 3, slot == 0, 7'h3f, slot == 0);"),
        ("        issue(1, 7'h7e, 8'hff);", CONCURRENT + "        issue(1, 7'h7e, 8'hff);"),
        ('        $display("P4_READ_TOKEN_PASS depth=%0d cycles=%0d addresses=%0d beats=%0d replacements=%0d faults=%0d",\n'
         '                 READ_DEPTH, compared_cycles, issued, beats, replacements, faults);',
         '        $display("P8_READ_TOKEN_PASS depth=%0d cycles=%0d addresses=%0d beats=%0d replacements=%0d faults=%0d concurrent=%0d",\n'
         '                 READ_DEPTH, compared_cycles, issued, beats, replacements, faults, concurrent_read_write_returns);'),
    ):
        source = replace(source, old, new)
    return source


def run(project, output, tool):
    if digest((project / TOP).read_bytes()) != TOP_SHA:
        raise ValueError("expected the exact fitted P8 verify-response top")
    original = (project / ARBITER).read_bytes()
    rewritten = candidate(original)
    if digest((project / MEMORY).read_bytes()) != MEMORY_SHA:
        raise ValueError("expected the P8 memory request and response types")

    output.mkdir(parents=True)
    baseline = output / "hawkeye_dma_bank_arbiter_control.sv"
    baseline.write_text(replace(original.decode(), "module hawkeye_dma_bank_arbiter #(", "module hawkeye_dma_bank_arbiter_control #("))
    revised = output / Path(ARBITER).name
    revised.write_bytes(rewritten)
    bench = output / "read_token_tb.sv"
    bench.write_text(p8_bench())
    environment = run_path(str(HERE.parent / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    depths = {}
    for depth in (3, 16):
        work = output / f"depth-{depth}"
        work.mkdir()
        obj = work / "obj"
        with (work / "build.log").open("x") as log:
            subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "-Wno-TIMESCALEMOD",
                            "--top-module", bench.stem, f"-GREAD_DEPTH={depth}", "--Mdir", obj,
                            project / MEMORY, baseline, revised, bench],
                           stdout=log, stderr=subprocess.STDOUT, env=environment, check=True, timeout=180)
        log_path = work / "run.log"
        with log_path.open("x") as log:
            subprocess.run([obj / f"V{bench.stem}"], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=30)
        matches = re.findall(rf"^P8_READ_TOKEN_PASS depth={depth} cycles=(\d+) addresses=(\d+) beats=(\d+) "
                             r"replacements=(\d+) faults=(\d+) concurrent=(\d+)$", log_path.read_text(), re.M)
        if len(matches) != 1:
            raise ValueError(f"missing exact P8 depth-{depth} proof in {log_path}")
        keys = ("checked_cycles", "issued_addresses", "retired_beats", "replacements", "faults", "concurrent_read_write_returns")
        depths[str(depth)] = dict(zip(keys, map(int, matches[0]), strict=True))
    receipt = {"schema": 1, "scope": "P8 direct Bank A read-token equivalence", "base_id": BASE,
               "physical_hardware": False, "cycle_exact": True, "control_sha256": ARBITER_SHA,
               "candidate_sha256": digest(rewritten), "memory_sha256": MEMORY_SHA, "top_sha256": TOP_SHA,
               "p4_bench_sha256": P4_BENCH_SHA, "p8_bench_sha256": digest(bench.read_bytes()),
               "driver_sha256": digest(Path(__file__).read_bytes()), "depths": depths}
    result = output / "result.json"
    result.write_text(json.dumps(receipt, indent=2) + "\n")
    checked_candidate(original, result)
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="exact P8 verify-response project")
    parser.add_argument("output", type=Path, help="fresh directed regression directory")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    simulator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    print(run(args.project.resolve(), args.output.resolve(), simulator))
