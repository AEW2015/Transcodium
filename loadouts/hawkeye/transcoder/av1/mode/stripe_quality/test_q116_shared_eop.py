#!/usr/bin/env python3
"""Check e049 shared EOP with exact BAR and native DMA capture consumers."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
from shutil import disk_usage
import subprocess

from replay_wide_av1_transport import replace
from stage_p1_wide_av1 import sha
from stage_q116_shared_eop import APP, BASE, PAYLOAD, PCIE, controls, sources


HERE = Path(__file__).resolve().parent
MODEL = HERE.parents[3] / "tests/hevc-native-replay"
BENCH = HERE / "q116_shared_hip_rx_tb.sv"
TOP = "hawkeye_pio_replay_tb"


def testbench():
    text = BENCH.read_text()
    for original, staged in (
        ("hawkeye_pcie_native_mailbox_control pcie",
         "hawkeye_pcie_native_mailbox_control #(.SHARED_RX_CAPTURE(1'b1)) pcie"),
        ("hawkeye_payload_transport_control #(.MEMORY_BANKS(1)) payload",
         "hawkeye_payload_transport_control #(.MEMORY_BANKS(1), .RX_DATA_CAPTURED(1'b1)) payload"),
        ("hawkeye_pcie_native_mailbox #(.SHARED_RX_CAPTURE(1'b1)) pcie",
         "hawkeye_pcie_native_mailbox #(.SHARED_RX_CAPTURE(1'b1), .SHARED_RX_EOP_CAPTURE(1'b1)) pcie"),
        ("hawkeye_payload_transport #(.MEMORY_BANKS(1), .RX_DATA_CAPTURED(1'b1)) payload",
         "hawkeye_payload_transport #(.MEMORY_BANKS(1), .RX_DATA_CAPTURED(1'b1), .RX_EOP_CAPTURED(1'b1)) payload"),
        ("hawkeye_pcie_native_mailbox pcie (",
         "hawkeye_pcie_native_mailbox #(.SHARED_RX_CAPTURE(1'b1)) pcie ("),
        ("hawkeye_payload_transport #(.MEMORY_BANKS(1)) payload",
         "hawkeye_payload_transport #(.MEMORY_BANKS(1), .RX_DATA_CAPTURED(1'b1)) payload"),
    ):
        text = replace(text, original, staged)
    text = replace(text, "        bubble(8);\n        reset = 0;", """        bubble(8);
        drive(900, 0, 0, 1, 1, 1, 8'h4a);
        @(posedge pcie_clk);
        @(negedge pcie_clk);
        reset = 0;""")
    return replace(text, "        for (int i = 0; i < 40; i++) drive", """        drive(901, 0, 1, 1, 0, 1, 8'h40);
        drive(902, 0, 0, 0, 1, 0, 8'h4a);
        for (int i = 0; i < 40; i++) drive""")


def compare(paired, output, verilator):
    model, hashes = controls(paired)
    changed = sources(model)
    tool_helpers = run_path(str(MODEL / "replay.py"))
    tool = tool_helpers["resolve_tool"](verilator)
    memory = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemAvailable:")))
    if memory < 12 * 1024**2 or disk_usage(output.parent).free < 8 * 1024**3 + 64 * 1024**2:
        raise ValueError("insufficient memory or disk headroom for the one-worker EOP miter")
    output.mkdir(mode=0o700)
    modules = {PCIE: "hawkeye_pcie_native_mailbox", APP: "hawkeye_native_dma_mailbox",
               PAYLOAD: "hawkeye_payload_transport"}
    comparisons = []
    for relative, module in modules.items():
        control = replace((model / relative).read_text(), f"module {module} ", f"module {module}_control ")
        if relative == PCIE:
            control = replace(control, "    hawkeye_native_dma_mailbox #(", "    hawkeye_native_dma_mailbox_control #(")
        before, after = output / f"{module}_control.sv", output / f"{module}.sv"
        before.write_text(control)
        after.write_bytes(changed[relative])
        comparisons.extend((before, after))

    source_bfm = (MODEL / "rtl/ip_model.sv").read_text()
    jtag, = re.findall(r"^module sld_virtual_jtag\b.*?^endmodule", source_bfm, re.M | re.S)
    hip, = re.findall(r"^module native_hip\b.*?^endmodule", source_bfm, re.M | re.S)
    hip = replace(hip, "assign dlup = 1'b1;", f"assign dlup = $root.{TOP}.link_up;")
    hip = replace(hip, "assign rx_st_err = 1'b0;", f"assign rx_st_err = $root.{TOP}.rx_error;")
    hip_bfm = output / "hip_bfm.sv"
    hip_bfm.write_text(jtag + "\n\n" + hip + "\n")
    bench = output / "shared_eop_tb.sv"
    bench.write_text(testbench())
    support = ("rtl/support/hawkeye_mem_pkg.sv", "rtl/support/hawkeye_frame_pkg.sv",
               "rtl/support/hawkeye_transaction_cdc.sv", "rtl/support/native_sg_writer.sv",
               "codec-rtl/native_stream_async_fifo.sv", "prepared/emif/hawkeye_pr_read_buffer.sv")
    native = sorted(set(name for name in hashes if name.startswith("prepared/native_dma/") and
                        name.endswith(".sv")) - {PAYLOAD})
    obj = output / "obj"
    with (output / "build.log").open("wb") as log:
        subprocess.run(["/usr/bin/time", "-v", "-o", output / "build.resources", tool, "--binary", "--timing", "--assert", "-j", "1", "-Wno-fatal", "--top-module", TOP,
                        "--Mdir", obj, "+define+HAWKEYE_DMA_SG=1", *(model / name for name in (*support, *native)),
                        hip_bfm, *comparisons, bench],
                       env=tool_helpers["verilator_environment"](tool), stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=180)
    print("EOP miter linked", flush=True)
    with (output / "run.log").open("wb") as log:
        subprocess.run([obj / f"V{TOP}"], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=30)
    result, = re.findall(r"^SHARED_HIP_RX_PASS (.+)$", (output / "run.log").read_text(), re.M)
    proof = {"scope": "e049 BAR and payload receive cycle equivalence with shared EOP",
             "parent_base_id": BASE, "physical_hardware": False, "routed_timing_verified": False,
             "variants": ["exact e049 data capture", "shared EOP enabled", "candidate EOP default"],
             "control_source_sha256": {name: hashes[name] for name in (*changed, *support, *native)},
             "candidate_source_sha256": {name: sha(data) for name, data in changed.items()},
             "hip_model_sha256": sha(hip_bfm.read_bytes()), "testbench_sha256": sha(bench.read_bytes()),
             "test_driver_sha256": sha(Path(__file__).read_bytes()), "transcript_sha256": sha((output / "run.log").read_bytes()),
             "checks": {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", result)}}
    (output / "result.json").write_text(json.dumps(proof, indent=2) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("paired", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    compare(args.paired, args.output, args.verilator)
