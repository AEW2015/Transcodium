#!/usr/bin/env python3
"""Run the existing receive comparison with exact P4 BAR routing and transport."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from stage_c2h_ar import HERE, checked_deck, digest, replace
from stage_c8_shared_hip_rx import APP, BASE, PAYLOAD, PCIE, sources


MODEL = HERE.parents[1] / "hevc-native-replay"
BENCH = HERE.parents[2] / "transcoder/av1/mode/stripe_quality/q116_shared_hip_rx_tb.sv"
TOP = "hawkeye_pio_replay_tb"
SUPPORT = ("rtl/support/hawkeye_mem_pkg.sv", "rtl/support/hawkeye_frame_pkg.sv",
           "rtl/support/hawkeye_transaction_cdc.sv", "rtl/support/native_sg_writer.sv",
           "codec-rtl/native_stream_async_fifo.sv", "prepared/emif/hawkeye_pr_read_buffer.sv")


def p4_bench():
    text = BENCH.read_text()
    text = replace(text, "legacy_eop, legacy_data_start, legacy_issue;", "legacy_eop, legacy_issue;")
    text = replace(text, ".legacy_empty, .legacy_data_start, .legacy_tlp", ".legacy_empty, .legacy_tlp")
    text = replace(text, ".legacy_eop, .legacy_data_start, .legacy_empty", ".legacy_eop, .legacy_empty")
    text = replace(text, "        assign bar_readdata = bar_selected ? selected_read_data : {20'habcd0, bar_address};",
                   """        wire [2:0][31:0] bar_read_sources;
        wire [2:0] bar_read_select;
        assign bar_read_sources[0] = {20'habcd0, bar_address};
        assign bar_read_select[0] = !bar_selected;
        assign bar_readdata = bar_selected ? selected_read_data : bar_read_sources[0];""")
    text = replace(text, ".bar_write, .bar_writedata, .bar_readdata, " + "\\\n",
                   ".bar_write, .bar_writedata, .bar_readdata, .bar_read_sources, .bar_read_select, " + "\\\n")
    text = replace(text, ".bar_readdata(selected_read_data), .bar_selected, .bulk_busy, " + "\\\n",
                   ".bar_readdata(selected_read_data), .bar_read_sources(bar_read_sources[2:1]), " + "\\\n"
                   "    .bar_read_select(bar_read_select[2:1]), .bar_selected, .bulk_busy, " + "\\\n")
    text = replace(text, "hawkeye_pcie_native_mailbox_control pcie",
                   "hawkeye_pcie_native_mailbox_control #(.SPLIT_COMPLETION_SOURCES(1'b1)) pcie")
    text = replace(text, "hawkeye_pcie_native_mailbox #(.SHARED_RX_CAPTURE(1'b1)) pcie",
                   "hawkeye_pcie_native_mailbox #(.SPLIT_COMPLETION_SOURCES(1'b1), .SHARED_RX_CAPTURE(1'b1)) pcie")
    text = replace(text, "hawkeye_pcie_native_mailbox pcie (`PCIE_PORTS)",
                   "hawkeye_pcie_native_mailbox #(.SPLIT_COMPLETION_SOURCES(1'b1)) pcie (`PCIE_PORTS)")
    return replace(text, ".RX_DATA_CAPTURED(1'b1)", ".RX_PAYLOAD_CAPTURED(1'b1)")


def compare(project, output, verilator):
    _, original = checked_deck(project, BASE)
    changed = sources(original)
    helper = run_path(str(MODEL / "replay.py"))
    tool = helper["resolve_tool"](verilator)
    output.mkdir()
    comparisons = []
    for name in (PCIE, APP, PAYLOAD):
        module = Path(name).stem
        before = output / f"{module}_control.sv"
        after = output / f"{module}.sv"
        control = replace(original[name].decode(), f"module {module} ", f"module {module}_control ")
        if name == PCIE:
            control = replace(control, "    hawkeye_native_dma_mailbox #(", "    hawkeye_native_dma_mailbox_control #(")
        before.write_text(control)
        after.write_bytes(changed[name])
        comparisons.extend((before, after))

    model = (MODEL / "rtl/ip_model.sv").read_text()
    jtag, = re.findall(r"^module sld_virtual_jtag\b.*?^endmodule", model, re.M | re.S)
    hip, = re.findall(r"^module native_hip\b.*?^endmodule", model, re.M | re.S)
    hip = replace(hip, "assign dlup = 1'b1;", f"assign dlup = $root.{TOP}.link_up;")
    hip = replace(hip, "assign rx_st_err = 1'b0;", f"assign rx_st_err = $root.{TOP}.rx_error;")
    bfm, bench = output / "hip_bfm.sv", output / "p4_shared_hip_rx_tb.sv"
    bfm.write_text(jtag + "\n\n" + hip + "\n")
    bench.write_text(p4_bench())
    native = sorted(name for name in original if name.startswith("prepared/native_dma/") and
                    name.endswith(".sv") and name != PAYLOAD)
    obj = output / "obj"
    env = helper["verilator_environment"](tool)
    with (output / "build.log").open("wb") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "-Wno-fatal", "--top-module", TOP,
                        "--Mdir", obj, "+define+HAWKEYE_DMA_SG=1", *(project / name for name in (*SUPPORT, *native)),
                        bfm, *comparisons, bench], env=env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
    transcript = output / "run.log"
    with transcript.open("wb") as log:
        subprocess.run([obj / f"V{TOP}"], env=env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=30)
    line, = re.findall(r"^SHARED_HIP_RX_PASS (.+)$", transcript.read_text(), re.M)
    result = {"scope": "Cycle comparison of exact P4 split BAR and bulk DMA receive paths",
              "parent_base_id": BASE, "physical_hardware": False, "routed_timing_measured": False,
              "control_sha256": {name: digest(original[name]) for name in (*changed, *SUPPORT, *native)},
              "candidate_sha256": {name: digest(data) for name, data in changed.items()},
              "source_testbench_sha256": digest(BENCH.read_bytes()), "testbench_sha256": digest(bench.read_bytes()),
              "bfm_sha256": digest(bfm.read_bytes()), "transcript_sha256": digest(transcript.read_bytes()),
              "checks": {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)}}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    compare(args.project, args.output, args.verilator)
