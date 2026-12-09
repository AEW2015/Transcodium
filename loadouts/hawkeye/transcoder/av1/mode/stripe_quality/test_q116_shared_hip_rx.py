#!/usr/bin/env python3
"""Compare the original, default, and opt-in q116 HIP receive paths cycle by cycle."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from replay_wide_av1_transport import replace
from stage_p1_wide_av1 import sha
from stage_q116_shared_hip_rx import APP, BASE, PAYLOAD, PCIE, controls, sources


HERE = Path(__file__).resolve().parent
MODEL = HERE.parents[3] / "tests/hevc-native-replay"
BENCH = HERE / "q116_shared_hip_rx_tb.sv"
TOP = "hawkeye_pio_replay_tb"


def compare(paired, output, verilator):
    model, hashes = controls(paired)
    changed = sources(model)
    tool_helpers = run_path(str(MODEL / "replay.py"))
    tool = tool_helpers["resolve_tool"](verilator)
    output.mkdir()
    modules = {PCIE: "hawkeye_pcie_native_mailbox", APP: "hawkeye_native_dma_mailbox",
               PAYLOAD: "hawkeye_payload_transport"}
    comparisons = []
    for relative, module in modules.items():
        control = replace((model / relative).read_text(), f"module {module} ", f"module {module}_control ")
        if relative == PCIE:
            control = replace(control, "hawkeye_native_dma_mailbox application (",
                              "hawkeye_native_dma_mailbox_control application (")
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
    support = ("rtl/support/hawkeye_mem_pkg.sv", "rtl/support/hawkeye_frame_pkg.sv",
               "rtl/support/hawkeye_transaction_cdc.sv", "rtl/support/native_sg_writer.sv",
               "codec-rtl/native_stream_async_fifo.sv")
    native = sorted(set(name for name in hashes if name.startswith("prepared/native_dma/") and
                        name.endswith(".sv")) - {PAYLOAD})
    obj = output / "obj"
    with (output / "build.log").open("wb") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "-Wno-fatal", "--top-module", TOP,
                        "--Mdir", obj, "+define+HAWKEYE_DMA_SG=1", *(model / name for name in (*support, *native)),
                        hip_bfm, *comparisons, BENCH],
                       env=tool_helpers["verilator_environment"](tool), stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=180)
    with (output / "run.log").open("wb") as log:
        subprocess.run([obj / f"V{TOP}"], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=30)
    result, = re.findall(r"^SHARED_HIP_RX_PASS (.+)$", (output / "run.log").read_text(), re.M)
    proof = {"scope": "exact q116 native HIP wrapper, BAR application, and payload transport cycle comparison",
             "parent_base_id": BASE, "physical_hardware": False, "routed_timing_verified": False,
             "variants": ["exact original", "shared opt-in", "candidate defaults"],
             "control_source_sha256": {name: hashes[name] for name in (*changed, *support, *native)},
             "candidate_source_sha256": {name: sha(data) for name, data in changed.items()},
             "hip_model_sha256": sha(hip_bfm.read_bytes()), "testbench_sha256": sha(BENCH.read_bytes()),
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
