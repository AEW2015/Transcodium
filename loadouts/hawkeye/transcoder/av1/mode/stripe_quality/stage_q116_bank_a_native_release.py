#!/usr/bin/env python3
"""Source-pin the e049 Bank A native reset cut and compare exact command and read drain."""

from argparse import ArgumentParser
from hashlib import file_digest
import json
from pathlib import Path
from runpy import run_path
import shutil
import sys

from stage_p1_wide_av1 import HAWKEYE, HERE, paired_sources, sha


BASE = "e0494d26ad3ecaa6b4178439f083b6f4e28f60469b742ceab256f0ea8179e218"
EMIF = "prepared/emif/hawkeye_codec_emif.sv"
BUFFER = "prepared/emif/hawkeye_pr_read_buffer.sv"
BATCH = "prepared/emif/hawkeye_emif_batch.sv"
READ_WINDOW = "prepared/emif/hawkeye_emif_read_window.sv"
MUX = "prepared/emif/hawkeye_emif_command_mux.sv"
BRIDGE = "prepared/emif/hawkeye_emif_bridge.sv"
PINS = {EMIF: "65340eecb2fdc1ecc0a193c589bd18337b39d3c9a4e172e6db5b170943b8a1a2",
        BUFFER: "05bb03fd6829bf5dfc72d846a4594230ad1dcdf786e93c7e7443c989b6877596",
        BATCH: "713831d47fe62860fd2ae03229eb7500397f633422669478ca0a95a455b3a1b2",
        READ_WINDOW: "b183fc81ec750a91ad7eb077df531670d80f489426f91f182a4462e2f8921451",
        MUX: "1e0652f0f4e55cb5ade891d6cd7d88d5a394865ffc24437fff467b877d14edba",
        BRIDGE: "0678a1534b548d562bd954409b343a51f0bb1b032d4201dca8599ecfcde1a471"}
TIMING = "signoff/p1/routed-timing.json"
TIMING_SHA = "c66e91add9ceb3843a5a4b9f14a7818c6fe89bf4aea2354a344cba9c84f4a912"
STA = "paired/fit-project/output_files/hawkeye_prores_av1_fit.sta.rpt"
STA_SHA = "2718f5fa64321ab5d3483f6b37c28739b01b682bb67c71e241cefa72b88f7fc1"
CLOCK = "ddr|bank_a_emif|bank_b_emif_core_usr_clk"
LAUNCH = "ddr|bank_a_emif|bank_b_emif|arch|arch_inst|non_hps.core_clks_rsts_inst|reset_sync_pri_sdc_anchor"
CAPTURE = "ddr|a_native_commands|read_bank"
DRAIN = HERE / "p1_bank_a_reset_read_drain_tb.sv"
RECEIPT = HERE / "p1-q116-bank-a-native-release-directed.json"
P4 = HAWKEYE / "tests/prores-lt-functional/p4-address"
sys.path.insert(0, str(P4))
from stage_c8_bank_a_native_release import BENCH, DIRECTED, LOCAL_RELEASE, native_release, test_module
from stage_read_token import simulate


def routed_path(root):
    timing = (root / TIMING).read_bytes()
    route = json.loads(timing)
    fit_prep = (root / "paired/fit-project/preparation.json").read_bytes()
    if (sha(timing) != TIMING_SHA or route["base_id"] != BASE or route["preparation_sha256"] != sha(fit_prep) or
            route["sta_report_sha256"] != STA_SHA or route["routed_timing_pass"]):
        raise ValueError("expected the exact failing e049 routed timing receipt")
    with (root / STA).open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != STA_SHA:
            raise ValueError("e049 STA report source changed")
    target_row = ["-1.018", LAUNCH, CAPTURE, CLOCK, CLOCK, "5.000", "-0.095", "5.951", "Slow 900mV 100C Model"]
    with (root / STA).open() as stream:
        if not any([field.strip() for field in line.strip().strip(";").split(";")] == target_row
                   for line in stream if "-1.018" in line and CAPTURE in line):
            raise ValueError("the exact e049 Bank A launch/capture row is missing")
    return {"from": LAUNCH, "to": CAPTURE, "clock": CLOCK, "period_ns": 5.000, "setup_slack_ns": -1.018,
            "bank_a_user_tns_ns": -80.418, "corner": target_row[-1], "routed_report_sha256": STA_SHA,
            "routed_summary_sha256": TIMING_SHA}


def exact_sources(root):
    pair = root / "paired"
    base, preparation, _ = paired_sources(pair)
    if base != BASE:
        raise ValueError("expected exact matching e049 fit and model")
    source_map = {}
    for name, expected in PINS.items():
        fit = (pair / "fit-project" / name).read_bytes()
        model = (pair / "model-project" / name).read_bytes()
        if fit != model or sha(fit) != expected or any(prep["direct_files"][name] != expected for prep in preparation.values()):
            raise ValueError(f"e049 routed/model source changed for {name}")
        source_map[name] = model
    changed = native_release(source_map[EMIF])
    checked = json.loads(DIRECTED.read_text())
    if sha(BENCH.read_bytes()) != checked["testbench_sha256"]:
        raise ValueError("shared Bank A command checker differs from the P4 proof")
    return source_map, changed


def checked_candidate(original):
    if sha(original) != PINS[EMIF]:
        raise ValueError("the Bank A overlay requires the original e049 EMIF wrapper")
    changed = native_release(original)
    receipt = json.loads(RECEIPT.read_text())
    if (receipt["parent_base_id"] != BASE or receipt["hardware_run"] or
            receipt["candidate_sha256"] != {EMIF: sha(changed)} or
            receipt["local_release_sha256"] != sha(LOCAL_RELEASE.encode()) or
            receipt["related_p4_release_receipt_sha256"] != sha(DIRECTED.read_bytes()) or
            receipt["testbench_sha256"][DRAIN.name] != sha(DRAIN.read_bytes())):
        raise ValueError("the e049 private reset overlay differs from its directed proof")
    return {EMIF: changed}


def drain_module(wrapper, suffix):
    memory_ready = wrapper.index("    wire a_bridge_idle,")
    declaration_end = wrapper.index("    hawkeye_ddr_ref_ready a_clock_check", memory_ready)
    bridge = wrapper.index("    hawkeye_emif_batch #(", declaration_end)
    end = wrapper.index("    wire b_reference_ready,", bridge)
    declarations = wrapper[memory_ready:declaration_end]
    for name in ("a_amm_ready", "a_amm_readdatavalid", "a_amm_read", "a_amm_write"):
        declarations = declarations.replace(f"    wire {name};\n", "")
    for width, name in ((255, "a_amm_readdata"), (24, "a_amm_address"), (6, "a_amm_burstcount")):
        declarations = declarations.replace(f"    wire [{width}:0] {name};\n", "")
    return f"""module p1_e049_read_drain_{suffix} (
    input logic a_memory_clk, a_memory_reset_n, a_cal_success, a_cal_failed,
    input logic a_amm_ready, a_amm_readdatavalid,
    input logic [255:0] a_amm_readdata,
    input logic a_arvalid, a_rready,
    input logic [63:0] a_araddr,
    input logic [7:0] a_arlen,
    input logic [6:0] a_arid,
    output logic a_memory_ready, a_arready, a_rvalid, a_rlast, a_idle, a_amm_read, a_amm_write,
    output logic [1:0] a_rresp,
    output logic [6:0] a_rid, a_amm_burstcount,
    output logic [24:0] a_amm_address,
    output logic [255:0] a_rdata
);
    wire a_awvalid = 0, a_wvalid = 0, a_bready = 1;
    wire [63:0] a_awaddr = '0;
    wire [6:0] a_awid = '0;
    wire [255:0] a_wdata = '0;
    wire [31:0] a_wstrb = '0;
    wire a_awready, a_wready, a_bvalid;
    wire [1:0] a_bresp;
    wire [6:0] a_bid;
{declarations}{wrapper[bridge:end]}endmodule
"""


def compare(root, output, verilator):
    path = routed_path(root)
    controls, candidate = exact_sources(root)
    output.mkdir()
    (output / "hawkeye_codec_emif.sv").write_bytes(candidate)
    before, after = controls[EMIF].decode(), candidate.decode()
    launch_definition = before[before.index("// verilator lint_off DECLFILENAME\n// Keep native read/write strobes"):]
    rtl = output / "p1_bank_a_native_release_controls.sv"
    rtl.write_text(test_module(before, "control") + test_module(after, "candidate") +
                   drain_module(before, "control") + drain_module(after, "candidate") + launch_definition)
    bench = output / BENCH.name
    proof = BENCH.read_text().replace("module bank_a_native_release_tb;", "module bank_a_native_release_tb;\n    p1_bank_a_reset_read_drain_tb read_drain();")
    proof = proof.replace("        $finish;", "        if (!read_drain.done) $fatal(1, \"e049 read drain did not complete\");\n        $finish;")
    bench.write_text(proof)
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    env = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"](tool)
    module_paths = [root / "paired/model-project" / rel for rel in PINS if rel != EMIF]
    marker = simulate(tool, env, output / "directed", bench, ["-Wno-DECLFILENAME", "-Wno-UNSIGNED"],
                      [*module_paths, rtl, DRAIN], "P4_BANK_A_NATIVE_RELEASE_PASS ")
    transcript = (output / "directed/run.log").read_text()
    drain = next(line for line in transcript.splitlines() if line.startswith("P1_E049_BANK_A_READ_DRAIN_PASS "))
    result = {"parent_base_id": BASE, "scope": "e049 Bank A native reset, queue and read drain RTL comparison",
              "routed_control": path, "fit_and_model_source_sha256": PINS,
              "related_p4_release_receipt_sha256": sha(DIRECTED.read_bytes()), "local_release_sha256": sha(LOCAL_RELEASE.encode()),
              "candidate_sha256": {EMIF: sha(candidate)}, "extracted_rtl_sha256": sha(rtl.read_bytes()),
              "testbench_sha256": {bench.name: sha(bench.read_bytes()), DRAIN.name: sha(DRAIN.read_bytes())},
              "command_reset_result": marker, "read_drain_result": drain, "hardware_run": False,
              "candidate_routed_timing_measured": False}
    (output / "p1-q116-bank-a-native-release-directed.json").write_text(json.dumps(result, indent=2) + "\n")
    print(marker, drain, sep="\n")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preview", "compare"))
    parser.add_argument("root", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if args.action == "preview":
        path = routed_path(args.root)
        _, changed = exact_sources(args.root)
        with args.output.open("xb") as output:
            output.write(changed)
        print(json.dumps({"path": path, "changes": {EMIF: sha(changed)}}, indent=2))
    else:
        compare(args.root, args.output, args.verilator)


if __name__ == "__main__":
    main()
