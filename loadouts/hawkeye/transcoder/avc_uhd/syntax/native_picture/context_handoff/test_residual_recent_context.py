#!/usr/bin/env python3
"""Reuse the isolated CABAC miter for direct decisions and shared-owner invalidation."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from stage_residual_bypass_feedback import ARITHMETIC, AVC, BRIDGE, HERE, change, controls
from stage_residual_recent_context import BASE_BRIDGE_SHA256, base_bridge, candidate


BYPASS_TEST = HERE / "residual_bypass_feedback_tb.sv"
BYPASS_RECEIPT = HERE / "sony-au0-residual-bypass-feedback.json"
TOP = "residual_bypass_feedback_tb"


def testbench():
    published = json.loads(BYPASS_RECEIPT.read_text())
    original = BYPASS_TEST.read_bytes()
    if sha256(original).hexdigest() != published["testbench_sha256"]:
        raise ValueError("the isolated CABAC miter differs from the directed baseline")
    text = change(original.decode(), "    input logic request_valid, response_ready,", """    input logic request_valid, response_ready, context_owner_active, owner_write,
    input logic [8:0] owner_index,
    input logic [6:0] owner_context,
    output logic recent_forward,""")
    text = change(text, "                initialized[update_index] <= 1;\n            end", """                initialized[update_index] <= 1;
            end else if (owner_write && !context_owner_active) begin
                contexts[owner_index] <= owner_context;
                initialized[owner_index] <= 1;
            end""")
    text = change(text, "        avc_cabac_residual_context bridge (.*);", """        avc_cabac_residual_context #(.ENABLE_RECENT_CONTEXT(1'b1)) bridge (.*);
        assign recent_forward = bridge.forward_recent;""")
    text = change(text, "        avc_cabac_residual_context_control bridge (.*);", """        avc_cabac_residual_context_control bridge (.*);
        assign recent_forward = 0;""")
    text = change(text, "    logic request_valid = 0, response_ready = 1;", """    logic request_valid = 0, response_ready = 1;
    logic context_owner_active = 1, owner_write = 0;
    logic [8:0] owner_index = 0;
    logic [6:0] owner_context = 0;
    wire [1:0] recent_forward;""")
    text = change(text, "            .request_mode, .request_context, .start_ready", """            .context_owner_active, .owner_write, .owner_index, .owner_context, .recent_forward(recent_forward[version]),
            .request_mode, .request_context, .start_ready""")
    text = change(text, "    int saved_bypasses, gated_bypasses, delayed_bits, stalled_responses, exact_decisions, mixed_responses;", """    int unchanged_bypasses, gated_bypasses, delayed_bits, stalled_responses, exact_decisions, mixed_responses;
    int recent_requests, saved_decisions, gated_recent, owner_invalidations, prior_recent;""")
    text = change(text, "        cycle <= cycle + 1;", """        cycle <= cycle + 1;
        if (recent_forward[0]) $fatal(1, "the control bypassed its registered context lookup");
        if (rst) recent_requests <= 0;
        else if (recent_forward[1]) recent_requests <= recent_requests + 1;""")
    text = change(text, "        expected = responses[0] + 1;", "        expected = responses[0] + 1;\n        prior_recent = recent_requests;")
    text = change(text, "            lookups[0] != lookups[1] || last_response[0] !== last_response[1])",
                  "            lookups[0] != lookups[1] + recent_requests || last_response[0] !== last_response[1])")
    text = change(text, """                if (response_cycle[1] + 1 != response_cycle[0]) $fatal(1, "bypass did not save exactly one cycle");
                saved_bypasses++;
            end else if (mode == 0) begin
                if (response_cycle[1] != response_cycle[0]) $fatal(1, "decision schedule changed");
                exact_decisions++;
            end""", """                if (response_cycle[1] != response_cycle[0]) $fatal(1, "bypass schedule changed");
                unchanged_bypasses++;
            end else if (mode == 0) begin
                if (recent_requests != prior_recent) begin
                    if (response_cycle[1] + 1 != response_cycle[0]) $fatal(1, "direct decision missed its one-cycle saving");
                    saved_decisions++;
                end else begin
                    if (response_cycle[1] != response_cycle[0]) $fatal(1, "ordinary decision schedule changed");
                    exact_decisions++;
                end
            end""")
    text = change(text, "        if (mode == 1 && command_hold != 0) gated_bypasses++;", """        if (mode == 0 && recent_requests != prior_recent && command_hold != 0) gated_recent++;
        if (mode == 1 && command_hold != 0) gated_bypasses++;""")
    text = change(text, "9'(index % 173)", "9'((index / 9) % 173)")
    text = change(text, "        transact(2'd3, 9'd5, 0, 0, 2);", """        transact(2'd0, 9'd409, 0, 0, 0);
        repeat (27) transact(2'd0, 9'd409, 3, 0, 6);

        repeat (4) begin
            @(negedge clk);
            context_owner_active = 0;
            owner_write = 1;
            owner_index = 409;
            owner_context = {6'd41, !last_response[0].mps};
            @(negedge clk);
            owner_write = 0;
            context_owner_active = 1;
            transact(2'd0, 9'd409, 0, 0, 0);
            if (recent_requests != prior_recent) $fatal(1, "an outside context-bank writer left a stale entry");
            owner_invalidations++;
        end
        transact(2'd3, 9'd5, 0, 0, 2);""")
    text = change(text, "        request_mode = 2'd1;\n        @(negedge clk);\n        if (request_ready != 0", """        request_mode = 2'd0;
        request_context = 409;
        prior_recent = recent_requests;
        @(negedge clk);
        if (recent_requests != prior_recent + 1) $fatal(1, "reset did not cover a held direct decision");
        if (request_ready != 0""")
    pos = text.index("        transact(2'd1, 9'd0, 0, 0, 0);\n        if (saved_bypasses")
    end = text.index("        $finish;", pos)
    return text[:pos] + """        transact(2'd0, 9'd409, 0, 0, 0);
        if (recent_requests != 0) $fatal(1, "reset left a committed context available to bypass the ROM");
        if (saved_decisions < 500 || exact_decisions < 110 || unchanged_bypasses < 300 || gated_recent != 27 ||
            owner_invalidations != 4 || gated_bypasses < 175 || delayed_bits < 200 || stalled_responses < 150)
            $fatal(1, "missing recent-state coverage");
        $display("RECENT_CONTEXT_PASS responses=%0d saved_decisions=%0d ordinary_decisions=%0d unchanged_bypasses=%0d gated_recent=%0d owner_invalidations=%0d gated_bypasses=%0d delayed_bits=%0d stalled_responses=%0d invalid=%0d reset_stalled=%0d",
                 mixed_responses, saved_decisions, exact_decisions, unchanged_bypasses, gated_recent, owner_invalidations,
                 gated_bypasses, delayed_bits, stalled_responses, 1, 1);
""" + text[end:]


def run(output, verilator):
    original = base_bridge()
    changed = candidate(original)
    _, arithmetic = controls()
    output.mkdir()
    baseline, overlay, decoder, bench = (output / name for name in
                                         ("avc_cabac_residual_context_control.sv", BRIDGE, ARITHMETIC, f"{TOP}.sv"))
    baseline.write_text(change(original.decode(), "module avc_cabac_residual_context (", "module avc_cabac_residual_context_control ("))
    overlay.write_bytes(changed)
    decoder.write_bytes(arithmetic)
    bench.write_text(testbench())
    tools = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    tool = tools["resolve_tool"](verilator)
    obj = output / "obj"
    with (output / "build.log").open("xb") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "--Wall", "-Wno-TIMESCALEMOD", "-Wno-DECLFILENAME",
                        "-j", "1", "--top-module", TOP, "--Mdir", obj, f"-I{AVC / 'cabac'}",
                        baseline, overlay, decoder, bench], env=tools["verilator_environment"](tool), stdout=log,
                       stderr=subprocess.STDOUT, timeout=180, check=True)
    with (output / "run.log").open("xb") as log:
        subprocess.run([obj / f"V{TOP}"], stdout=log, stderr=subprocess.STDOUT, timeout=30, check=True)
    line, = re.findall(r"^RECENT_CONTEXT_PASS (.+)$", (output / "run.log").read_text(), re.M)
    record = {"scope": "opt-in direct residual decision with the latest authoritative context", "physical_hardware": False,
              "control_bridge_sha256": BASE_BRIDGE_SHA256, "candidate_bridge_sha256": sha256(changed).hexdigest(),
              "arithmetic_sha256": sha256(arithmetic).hexdigest(), "testbench_sha256": sha256(bench.read_bytes()).hexdigest(),
              "baseline_directed_sha256": sha256(BYPASS_RECEIPT.read_bytes()).hexdigest(),
              "directed": {name: int(value) for name, value in re.findall(r"(\w+)=(\d+)", line)}}
    (output / "result.json").write_text(json.dumps(record, indent=2) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    run(args.output, args.verilator)
