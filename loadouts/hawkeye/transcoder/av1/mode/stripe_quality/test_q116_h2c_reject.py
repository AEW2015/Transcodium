#!/usr/bin/env python3
"""Compare exact H2C service while a rejected beat retires from its capture."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from replay_wide_av1_transport import HAWKEYE, replace
from stage_p1_wide_av1 import sha
from stage_q116_h2c_reject import BASE, CONTROL, H2C, candidate, control
from test_q116_h2c_completion_capture import BENCH, MEM_FILES, testbench as completion_bench


def testbench(bench):
    completion_bench(bench)
    original = bench.read_text()
    text = replace(original, "    logic previous_rx_eop;", """    logic previous_rx_eop, waiting_for_reject;
    int staged_rejects = 0;""")
    text = replace(text, """            if ({cmd_ready, slot_held, read_valid, read_data_offer, read_tlp, mem_bank, mem_request,
                 done_valid, quarantine, status} !==
                {control_cmd_ready, control_slot_held, control_read_valid, control_read_data_offer, control_read_tlp,
                 control_mem_bank, control_mem_request, control_done_valid, control_quarantine, control_status})
                $fatal(1, "candidate changed the H2C transport interface in cycle %0d", compared_cycles);
        end
    end""", """            if ({cmd_ready, slot_held, read_valid, read_data_offer, read_tlp, mem_bank, mem_request} !==
                {control_cmd_ready, control_slot_held, control_read_valid, control_read_data_offer,
                 control_read_tlp, control_mem_bank, control_mem_request})
                $fatal(1, "candidate changed H2C service in cycle %0d", compared_cycles);
            if (control_quarantine && control_status == 3 && !quarantine) begin
                if (waiting_for_reject || !control_done_valid || done_valid || status != 0)
                    $fatal(1, "rejection did not wait exactly one edge in cycle %0d", compared_cycles);
                waiting_for_reject = 1;
                staged_rejects++;
            end else begin
                if ({done_valid, quarantine, status} !== {control_done_valid, control_quarantine, control_status})
                    $fatal(1, "unexpected terminal divergence in cycle %0d", compared_cycles);
                waiting_for_reject = 0;
            end
        end else waiting_for_reject = 0;
    end""")
    text = replace(text, "        for (int bad = 0; bad < 4; bad++) begin", """        // The rejected header blocks even a valid next beat. Revoking the
        // owner on the following edge must also keep the original fault.
        for (int revoke = 0; revoke < 2; revoke++) begin
            reset();
            submit(64'h100008000, 32, 32, 0);
            issue(64'h100008000, 32);
            header(32, 32, 0, 0);
            rx_tlp[90] = !rx_tlp[90];
            @(negedge clk);
            header(32, 32, 0, 0);
            bus_master = revoke == 0;
            empty_rx();
            if (dut.capture_header || dut.capture_body)
                $fatal(1, "a beat behind the rejected header reached private capture");
            receive_done(3, 0, 1);
            bus_master = 1;
        end

        for (int bad = 0; bad < 4; bad++) begin""")
    # The declaration and pass marker are derived from the previous measured miter.
    text = replace(text, "        $display(\"HAWKEYE_H2C_PASS", """        if (staged_rejects != 22) $fatal(1, "unexpected terminal fault coverage");
        $display("H2C_REJECT_STAGED one_cycle=%0d", staged_rejects);
        $display("HAWKEYE_H2C_PASS""")
    bench.write_text(text)
    return sha(original.encode())


def compare(paired, output, verilator):
    model, original = control(paired)
    changed = candidate(original)
    output.mkdir()
    before, after, bench = output / "hawkeye_dma_h2c_control.sv", output / Path(H2C).name, output / BENCH
    before.write_text(replace(original.decode(), "module hawkeye_dma_h2c #(", "module hawkeye_dma_h2c_control #("))
    after.write_bytes(changed)
    previous_bench_sha = testbench(bench)
    helper = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](verilator)
    environment = helper["verilator_environment"](tool)
    obj = output / "obj"
    with (output / "build.log").open("xb") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-Wno-fatal", "--unroll-count", "512", "-j", "1",
                        "--top-module", bench.stem, "--Mdir", obj, *(model / name for name in MEM_FILES), before, after, bench],
                       env=environment, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
    transcript = output / "run.log"
    with transcript.open("xb") as log:
        subprocess.run([obj / f"V{bench.stem}"], env=environment, cwd=output, stdout=log, stderr=subprocess.STDOUT,
                       timeout=40, check=True)
    text = transcript.read_text()
    line, = re.findall(r"^H2C_CAPTURE_EXACT (.+)$", text, re.M)
    delayed, = re.findall(r"^H2C_REJECT_STAGED one_cycle=(\d+)$", text, re.M)
    if "HAWKEYE_H2C_PASS " not in text:
        raise ValueError("H2C completion and retirement tests did not finish")
    result = {"scope": "Exact a43436 H2C receive, retirement and malformed-beat staging",
              "parent_base_id": BASE, "physical_hardware": False, "routed_timing_measured": False,
              "control_sha256": CONTROL, "candidate_sha256": sha(changed),
              "control_bench_sha256": previous_bench_sha, "candidate_bench_sha256": sha(bench.read_bytes()),
              "transcript_sha256": sha(transcript.read_bytes()), "faults_retired_one_cycle_later": int(delayed),
              "checks": {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)}}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("paired", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    compare(args.paired, args.output, args.verilator)
