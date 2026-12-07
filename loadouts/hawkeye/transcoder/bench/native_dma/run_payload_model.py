#!/usr/bin/env python3
"""Drive the staged physical shell's legacy, PIO and bulk payload interfaces."""
import argparse
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SHELL = HERE.parent.parent / "shell"
sys.path.insert(0, str(SHELL))
from prepare_codec_fit import PROJECT, qsf_files
from prepare_native_mailbox import replace_once
from run_pio_replay import synthetic_persona


def bench_source():
    text = (SHELL / "hawkeye_pio_replay_tb.sv").read_text()
    text = text.split("    task automatic collect_frame(", 1)[0]
    edits = [
        ("    logic rx_valid = 0, tx_ready = 0;",
         """    logic rx_valid = 0, tx_ready = 0, rx_sop = 0, rx_eop = 0;
    logic [7:0] rx_bar = 8'b1;
    logic [3:0] cfg_address = 4'hf;
    logic [31:0] cfg_value = 32'h00000040;"""),
        ("force dut.pcie.cfg_address = 4'hf;", "force dut.pcie.cfg_address = cfg_address;"),
        ("force dut.pcie.cfg_value = 32'h00000040;", "force dut.pcie.cfg_value = cfg_value;"),
        ("force dut.pcie.rx_sop = rx_valid;", "force dut.pcie.rx_sop = rx_sop;"),
        ("force dut.pcie.rx_eop = rx_valid;", "force dut.pcie.rx_eop = rx_eop;"),
        ("force dut.pcie.rx_bar = 8'b1;", "force dut.pcie.rx_bar = rx_bar;"),
        ("        rx_valid = 1;\n        @(negedge pcie_clk);",
         "        rx_valid = 1;\n        rx_sop = 1;\n        rx_eop = 1;\n        rx_bar = 1;\n        @(negedge pcie_clk);"),
        ("        do @(posedge pcie_clk); while (!tx_valid);",
         "        do @(posedge pcie_clk); while (!tx_valid || tx_data[31:24] != 8'h4a);"),
        ("8'h67, offset[7:0], CARD", "8'h67, 1'b0, offset[6:0], CARD"),
        ("        command.input_length = stream ? 40 : 8;", "        command.input_length = stream ? 40 : 27;"),
    ]
    for before, after in edits:
        text = replace_once(text, before, after)
    return text + (HERE / "payload_model_cases.svh").read_text()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("codec_sources", type=Path)
    parser.add_argument("--iverilog", default="iverilog")
    parser.add_argument("--vvp", default="vvp")
    parser.add_argument("--ivl", type=Path)
    args = parser.parse_args()
    project = args.project.resolve(strict=True)
    donor_sources = args.codec_sources.resolve(strict=True) / "sources"
    _, files = qsf_files(project, PROJECT)
    output = project / "payload-model"
    output.mkdir(exist_ok=True)
    synthetic = synthetic_persona(project, output)
    sources = [path for path, assignment in files.items() if assignment != "QIP_FILE"
               and (not path.is_relative_to(donor_sources) or path.name == "native_stream_async_fifo.sv")
               and path.name not in {"hawkeye_prores_persona.sv", "prores_av1_persona_lane.sv"}]
    bench = output / "payload_model_tb.sv"
    bench.write_text(bench_source())
    support = [SHELL / name for name in ("pio_persona_bfm.sv", "pio_emif_bfm.sv", "arria10_pr_avmm_bfm.sv")]
    compile_options = [args.iverilog]
    runtime = [args.vvp]
    if args.ivl:
        compile_options.extend(("-B", str(args.ivl)))
        runtime.extend(("-M", str(args.ivl)))
    binary = output / "replay.vvp"
    command = [*compile_options, "-g2012", "-i", "-DHAWKEYE_DMA_SG=1", "-DHAWKEYE_GCK0_156=1",
               "-I", str(project), "-s", "hawkeye_pio_replay_tb", "-o", str(binary),
               *map(str, sources + [synthetic, bench] + support)]
    with (output / "compile.log").open("w") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)
    result = subprocess.run(runtime + [str(binary)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, timeout=30)
    (output / "run.log").write_text(result.stdout)
    print(result.stdout, end="")
    if result.returncode or "HAWKEYE_PAYLOAD_MODEL_PASS" not in result.stdout:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
