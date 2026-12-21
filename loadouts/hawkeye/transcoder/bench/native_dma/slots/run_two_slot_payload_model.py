#!/usr/bin/env python3
"""Exercise the staged two-slot board wrapper with PCIe, DDR and codec models."""

import argparse
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from run_payload_model import PROJECT, SHELL, bench_source, qsf_files, replace_once


def wrapper_bench():
    text = bench_source().split("    localparam logic [63:0] HOST_INPUT", 1)[0]
    text = replace_once(text, "tx_ready <= tx_cycle[1:0] != 0;", "tx_ready <= !tx_hold && tx_cycle[1:0] != 0;")
    first = text.index("    pio_emif_bfm a (")
    last = text.index("    initial begin\n        // Model", first)
    devices = """    two_slot_payload_emif_bfm a (.clk(a_memory_clk), .reset,
                    .read_request(dut.ddr.a_amm_read), .write_request(dut.ddr.a_amm_write),
                    .address(dut.ddr.a_amm_address), .write_data(dut.ddr.a_amm_writedata),
                    .byte_enable(dut.ddr.a_amm_byteenable), .ready(a_ready),
                    .read_valid(a_read_valid), .read_data(a_read_data));
    assign b_ready = 1;
    assign b_read_valid = 0;
    assign b_read_data = 0;
    always @(posedge b_memory_clk) if (!reset && (dut.ddr.b_amm_read || dut.ddr.b_amm_write))
        $fatal(1, "inactive Bank B generated a DDR command");

"""
    return text[:first] + devices + text[last:] + (HERE / "two_slot_payload_model_cases.svh").read_text()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--iverilog", default="iverilog")
    parser.add_argument("--vvp", default="vvp")
    parser.add_argument("--ivl", type=Path)
    args = parser.parse_args()
    project = args.project.resolve(strict=True)
    output = project / "two-slot-payload-model"
    output.mkdir(exist_ok=True)
    _, files = qsf_files(project, PROJECT)
    codec = project / "codec-rtl"
    sources = [path for path, kind in files.items() if kind != "QIP_FILE"
               and (not path.is_relative_to(codec) or path.name in {
                   "frame_gate_two_slots.sv", "native_stream_async_fifo.sv"
               })]
    model = output / "codec_bfm.sv"
    header = (codec / "prores_host_slot_lane.sv").read_text().split("\n);", 1)[0]
    model.write_text(header + "\n);\n" + (HERE / "two_slot_payload_codec_bfm.svh").read_text())
    bench = output / "board_tb.sv"
    bench.write_text(wrapper_bench())
    compile_args, run_args = [args.iverilog], [args.vvp]
    if args.ivl:
        compile_args += ["-B", str(args.ivl)]
        run_args += ["-M", str(args.ivl)]
    binary = output / "replay.vvp"
    compile_args += ["-g2012", "-i", "-DHAWKEYE_DMA_SG=1", "-DHAWKEYE_GCK0_156=1", "-I", str(project),
                     "-s", "hawkeye_pio_replay_tb", "-o", str(binary),
                     *map(str, sources + [model, bench, SHELL / "arria10_pr_avmm_bfm.sv"])]
    with (output / "compile.log").open("w") as log:
        subprocess.run(compile_args, stdout=log, stderr=subprocess.STDOUT, check=True)
    result = subprocess.run(run_args + [str(binary)], text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=90)
    (output / "run.log").write_text(result.stdout)
    print(result.stdout, end="")
    if result.returncode or "HAWKEYE_TWO_SLOT_PAYLOAD_PASS" not in result.stdout:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
