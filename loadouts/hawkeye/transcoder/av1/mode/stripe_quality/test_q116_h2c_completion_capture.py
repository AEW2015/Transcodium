#!/usr/bin/env python3
"""Compare exact q116 H2C completion capture on the same input clock edges."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess
import sys

from replay_wide_av1_transport import HAWKEYE, replace
from stage_p1_wide_av1 import sha
from stage_q116_h2c_completion_capture import BASE, H2C, H2C_SHA, candidate, control


HERE = Path(__file__).resolve().parent
CASES = HERE / "q116_h2c_capture_cases.sv.inc"
P4 = HAWKEYE / "tests/prores-lt-functional/p4-address"
BENCH = "hawkeye_dma_h2c_tb.sv"
MEM_FILES = ("rtl/support/hawkeye_mem_pkg.sv", "prepared/emif/hawkeye_emif_batch.sv",
             "prepared/emif/hawkeye_emif_bridge.sv", "prepared/emif/hawkeye_emif_command_mux.sv",
             "prepared/emif/hawkeye_emif_read_window.sv")
RPT_SHA = "435c178dac1f54f73a1fe7e3936050b872b9fe6ece8ce7905a358b1058d448ff"
ROUTE = HERE / "p1-q116-shared-packed-routed-result.json"


def testbench(output):
    # Use the existing 256-byte completion and DDR retirement scoreboard.
    sys.path.insert(0, str(P4))
    make_bench = run_path(str(P4 / "run_h2c_issued_length.py"))["p4_testbench"]
    make_bench(output)
    base = output.read_text()
    text = replace(base, "    logic read_valid, read_issue = 0;", "    logic read_valid, read_data_offer, read_issue = 0;")
    text = replace(text, "    logic amm_read, amm_write, amm_ready, amm_readdatavalid;", """    logic control_cmd_ready, control_slot_held, control_read_valid, control_read_data_offer;
    logic control_mem_bank, control_done_valid, control_quarantine;
    logic [2:0] control_status;
    logic [255:0] control_read_tlp;
    mem_request_t control_mem_request;
    hawkeye_dma_h2c_control #(.DUAL_SLOT(1'b1), .COMPLETION_TIMEOUT(256), .STORE_TIMEOUT(256)) reference (
        .cmd_ready(control_cmd_ready), .slot_held(control_slot_held), .read_valid(control_read_valid),
        .read_data_offer(control_read_data_offer), .read_tlp(control_read_tlp), .mem_bank(control_mem_bank),
        .mem_request(control_mem_request), .done_valid(control_done_valid), .quarantine(control_quarantine),
        .status(control_status), .*
    );

    int compared_cycles = 0, adjacent_packets = 0;
    logic previous_rx_eop;
    always @(posedge clk) begin
        previous_rx_eop <= reset_n && rx_valid && rx_eop;
        if (reset_n && previous_rx_eop && rx_valid && rx_sop) adjacent_packets <= adjacent_packets + 1;
    end
    always @(negedge clk) begin
        #1ps;
        if (reset_n) begin
            compared_cycles++;
            if ({cmd_ready, slot_held, read_valid, read_data_offer, read_tlp, mem_bank, mem_request,
                 done_valid, quarantine, status} !==
                {control_cmd_ready, control_slot_held, control_read_valid, control_read_data_offer, control_read_tlp,
                 control_mem_bank, control_mem_request, control_done_valid, control_quarantine, control_status})
                $fatal(1, "candidate changed the H2C transport interface in cycle %0d", compared_cycles);
        end
    end

    logic amm_read, amm_write, amm_ready, amm_readdatavalid;""")
    text = replace(text, "    initial begin\n        reset();", CASES.read_text() + "\n    initial begin\n        reset();")
    text = replace(text, "        $display(\"HAWKEYE_H2C_PASS", "        classification_checks();\n        $display(\"HAWKEYE_H2C_PASS")
    output.write_text(text)
    return sha(base.encode())


def route(paired):
    rpt = paired / "fit-project/output_files/hawkeye_prores_av1_fit.sta.rpt"
    timing = json.loads((paired.parent / "signoff/p1/routed-timing.json").read_text())
    if timing["base_id"] != BASE or timing["sta_report_sha256"] != RPT_SHA or sha(rpt.read_bytes()) != RPT_SHA:
        raise ValueError("expected the exact routed bfeef5f3 timing report")
    observed = json.loads(ROUTE.read_text())
    path = next(group["pcie_upload"] for group in observed.values() if isinstance(group, dict) and "pcie_upload" in group)
    terms = ("-0.146", "pcie|shared_rx_capture.data_q[68]", "payload_dma|bulk_upload|upload|capture_low")
    if not any(all(term in line for term in terms) for line in rpt.read_text().splitlines()):
        raise ValueError("the routed completion-capture path is absent")
    return path


def compare(paired, output, verilator):
    model, original = control(paired)
    moved = candidate(original)
    routed_path = route(paired)
    output.mkdir()
    before, after, bench = output / "hawkeye_dma_h2c_control.sv", output / Path(H2C).name, output / BENCH
    before.write_text(replace(original.decode(), "module hawkeye_dma_h2c #(", "module hawkeye_dma_h2c_control #("))
    after.write_bytes(moved)
    original_bench_sha = testbench(bench)
    tool_helpers = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))
    tool = tool_helpers["resolve_tool"](verilator)
    obj = output / "obj"
    with (output / "build.log").open("xb") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-Wno-fatal", "--unroll-count", "512", "-j", "1",
                        "--top-module", bench.stem, "--Mdir", obj, *(model / name for name in MEM_FILES), before, after, bench],
                       env=tool_helpers["verilator_environment"](tool), stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=180)
    with (output / "run.log").open("xb") as log:
        subprocess.run([obj / f"V{bench.stem}"], cwd=output, stdout=log, stderr=subprocess.STDOUT, timeout=40, check=True)
    log = (output / "run.log").read_text()
    line, = re.findall(r"^H2C_CAPTURE_EXACT (.+)$", log, re.M)
    if "HAWKEYE_H2C_PASS " not in log:
        raise ValueError("previous H2C tests did not complete")
    result = {"scope": "q116 H2C split capture cycle-exact comparison including completion and terminal faults",
              "parent_base_id": BASE, "physical_hardware": False, "routed_timing_verified": False,
              "parent_sta_report_sha256": RPT_SHA, "parent_setup_path": routed_path,
              "control_sha256": H2C_SHA, "candidate_sha256": sha(moved),
              "control_h2c_bench_sha256": original_bench_sha, "generated_bench_sha256": sha(bench.read_bytes()),
              "directed_cases_sha256": sha(CASES.read_bytes()),
              "support_sha256": {name: sha((model / name).read_bytes()) for name in MEM_FILES},
              "checks": {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)}}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("paired", type=lambda path: Path(path).resolve())
    parser.add_argument("output", type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    compare(args.paired, args.output, args.verilator)
