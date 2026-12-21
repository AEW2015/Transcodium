#!/usr/bin/env python3
"""Compare the exact fitted capture cones against their proposed timing cuts."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
from shutil import disk_usage
import subprocess

from stage_p1_wide_av1 import sha
from stage_q116_bank_address_and_rx_valid import ADDRESS, PAYLOAD, READ_ADDRESS, READ_OFFSET, RX_CAPTURE, RX_CONTROL, stage


HERE = Path(__file__).resolve().parent


def sample_module(name, body):
    return f"""module {name} (
    input logic core_clk, reset_n, rx_valid, rx_sop, rx_error,
    output logic rx_sample_valid, rx_sample_sop, rx_sample_error
);
{body}
endmodule
"""


def bench(control, candidate):
    original_rx = (control / PAYLOAD).read_text()
    updated_rx = (candidate / PAYLOAD).read_text()
    original_ar = (control / ADDRESS).read_text()
    updated_ar = (candidate / ADDRESS).read_text()
    if (RX_CONTROL not in original_rx or RX_CAPTURE not in updated_rx or READ_ADDRESS not in original_ar or
            READ_OFFSET not in updated_ar or "assign araddr = native_read_offset(stage_araddr);" not in updated_ar):
        raise ValueError("the test must use the exact staged receive and address expressions")
    return sample_module("control_sample", RX_CONTROL) + sample_module("candidate_sample", RX_CAPTURE) + """
module q116_capture_leaf_tb;
    logic core_clk = 0;
    logic reset_n = 0, rx_valid = 0, rx_sop = 0, rx_error = 0;
    logic [2:0] original_sample, changed_sample;
    logic [32:0] stage_araddr;
    logic [63:0] araddr;
    localparam logic [63:0] DDR_BASE = 0, DONOR_BASE = 64'h102000000;
    control_sample original(core_clk, reset_n, rx_valid, rx_sop, rx_error,
        original_sample[2], original_sample[1], original_sample[0]);
    candidate_sample updated(core_clk, reset_n, rx_valid, rx_sop, rx_error,
        changed_sample[2], changed_sample[1], changed_sample[0]);
""" + READ_ADDRESS + "\n" + READ_OFFSET + """
    task automatic tick();
        #1 core_clk = 1;
        #1;
        if (original_sample !== changed_sample) $fatal(1, "sampled HIP qualifier changed");
        core_clk = 0;
    endtask
    initial begin
        for (int group_id = 0; group_id < 256; group_id++) begin
            for (int pattern = 0; pattern < 52; pattern++) begin
                logic [24:0] low;
                if (pattern == 0) low = 0;
                else if (pattern == 1) low = '1;
                else if (pattern < 27) low = 25'd1 << (pattern - 2);
                else low = ~(25'd1 << (pattern - 27));
                stage_araddr = {8'(group_id), low};
                #1;
                if (araddr !== native_read_offset(stage_araddr))
                    $fatal(1, "translated read address changed at %h", stage_araddr);
            end
        end
        for (int prior = 0; prior < 16; prior++) begin
            for (int next_state = 0; next_state < 16; next_state++) begin
                logic [2:0] previous_sample;
                {reset_n, rx_valid, rx_sop, rx_error} = 4'(prior);
                tick();
                previous_sample = original_sample;
                {reset_n, rx_valid, rx_sop, rx_error} = 4'(next_state);
                #1;
                if (previous_sample !== changed_sample) $fatal(1, "qualifier advanced before the capture edge");
                tick();
            end
        end
        $display("Q116_BANK_RX_PASS address_cases=13312 transition_pairs=256");
        $finish;
    end
endmodule
"""


def compare(paired, work, verilator):
    memory_kib = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines()
                          if line.startswith("MemAvailable:")))
    if memory_kib < 12 * 1024**2 or disk_usage(work.parent).free < 8 * 1024**3 + 64 * 1024**2:
        raise ValueError("insufficient RAM or disk for the addressed capture comparison")
    tools = run_path(str(HERE.parents[3] / "tests/hevc-native-replay/replay.py"))
    tool = tools["resolve_tool"](verilator)
    work.mkdir(mode=0o700)
    candidate = work / "source"
    stage(paired, candidate)
    source = work / "q116_capture_leaf_tb.sv"
    source.write_text(bench(paired / "model-project", candidate))
    obj = work / "obj"
    with (work / "build.log").open("wb") as log:
        subprocess.run(["nice", "-n", "17", tool, "--binary", "--timing", "--assert", "--timescale", "1ns/1ns",
                        "-j", "1", "--Mdir", obj, "--top-module", "q116_capture_leaf_tb", source],
                       env=tools["verilator_environment"](tool), stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=90)
    run = subprocess.run([obj / "Vq116_capture_leaf_tb"], capture_output=True, check=True, timeout=30)
    if b"Q116_BANK_RX_PASS address_cases=13312 transition_pairs=256" not in run.stdout:
        raise ValueError("missing differential pass marker")
    (work / "replay.log").write_bytes(run.stdout)
    result = json.loads((candidate / "result.json").read_bytes())
    result.update(address_cases=13312, transition_pairs=256,
                  test_driver_sha256=sha(Path(__file__).read_bytes()), testbench_sha256=sha(source.read_bytes()),
                  replay_sha256=sha(run.stdout))
    (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("paired", type=lambda value: Path(value).resolve())
    parser.add_argument("work", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    compare(args.paired, args.work, args.verilator)
