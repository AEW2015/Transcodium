#!/usr/bin/env python3
"""Cut the measured Bank A fabric-to-HMC command path in the exact P4 deck."""

from argparse import ArgumentParser
import json
from pathlib import Path

from stage import replace
from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks


BASE = "f93ca78aa1bf6a8dd782b3ceceb81dd1d6242d26dce885f5582e856554675872"
EMIF = "prepared/emif/hawkeye_codec_emif.sv"
CONTROL_SHA = "f500c127ae16816593215b6c0fd0bfcb87f088534f446e73c63ef7b0e08619e2"
LAUNCH = HERE / "hawkeye_emif_registered_launch.sv"
TESTBENCH = HERE / "hmc_registered_launch_tb.sv"
DIRECTED = HERE / "c8-hmc-registered-launch-directed.json"


def registered_launch(original):
    source = replace(original.decode(), "    wire a_command_valid, a_command_empty, a_launch_write;", """    wire a_command_valid, a_command_empty, a_launch_write;
    wire a_launch_ready, a_launch_empty;
    wire [319:0] a_launch_payload;""")
    source = replace(source, """        .output_valid(a_command_valid), .output_ready(a_memory_ready && a_amm_ready),
        .output_payload({a_launch_write, a_amm_address, a_amm_writedata, a_amm_byteenable, a_amm_burstcount}),
        .empty(a_command_empty)
    );
    assign a_amm_read = a_memory_ready && a_command_valid && !a_launch_write;
    assign a_amm_write = a_memory_ready && a_command_valid && a_launch_write;""", """        .output_valid(a_command_valid), .output_ready(a_launch_ready),
        .output_payload({a_launch_write, a_launch_payload}),
        .empty(a_command_empty)
    );
    hawkeye_emif_registered_launch a_hmc_launch (
        .clk(a_memory_clk), .reset_n(a_memory_reset_n), .calibrated(a_memory_ready),
        .command_valid(a_command_valid), .command_write(a_launch_write),
        .command_payload(a_launch_payload), .command_ready(a_launch_ready),
        .hmc_ready(a_amm_ready), .hmc_read(a_amm_read), .hmc_write(a_amm_write),
        .hmc_payload({a_amm_address, a_amm_writedata, a_amm_byteenable, a_amm_burstcount}),
        .empty(a_launch_empty)
    );""")
    source = replace(source, "    assign a_idle = a_command_empty &&",
                     "    assign a_idle = a_launch_empty && a_command_empty &&")
    # Both prepared decks already compile this wrapper as one source file.
    return source.encode() + b"\n// verilator lint_off DECLFILENAME\n" + LAUNCH.read_bytes() + b"// verilator lint_on DECLFILENAME\n"


def bank_a_launch(original):
    if digest(original) != CONTROL_SHA:
        raise ValueError("expected the exact routed P4 EMIF wrapper")
    return registered_launch(original)


def sources(project):
    _, direct = checked_deck(project, BASE)
    return {EMIF: bank_a_launch(direct[EMIF])}


def checked_sources(original):
    data = bank_a_launch(original)
    proof = json.loads(DIRECTED.read_text())
    if (proof["parent_base_id"] != BASE or proof["physical_hardware"] or proof["routed_timing_measured"] or
            proof["wrapper_sha256"] != digest(data) or proof["launch_rtl_sha256"] != digest(LAUNCH.read_bytes()) or
            proof["testbench_sha256"] != digest(TESTBENCH.read_bytes()) or proof["peak_consecutive_commands"] != 80):
        raise ValueError("the staged Bank A launch does not match the directed replay")
    return {EMIF: data}


def stage(control, output):
    decks = {name: checked_deck(control / name, BASE) for name in ("fit-project", "model-project")}
    preparation, fit = decks["fit-project"]
    _, model = decks["model-project"]
    qsf = f"{PROJECT}.qsf"
    if fit.keys() != model.keys() or any(fit[name] != model[name] for name in fit if name != qsf):
        raise ValueError("P4 control model and fit sources differ")
    changes = checked_sources(fit[EMIF])
    identity = {**preparation["base_id_preimage"], "parent": BASE,
                "p4_registered_hmc_launch_sha256": digest(changes[EMIF]),
                "p4_registered_hmc_launch_receipt_sha256": digest(DIRECTED.read_bytes())}
    base = write_decks(output, decks, changes, identity)
    for name in decks:
        checked_deck(output / name, base)
    result = {"scope": "P4 Bank A registered HMC launch, paired source staging", "base_id": base,
              "parent_base_id": BASE, "physical_hardware": False, "routed_timing_measured": False,
              "preparation_sha256": {name: digest((output / name / "preparation.json").read_bytes())
                                     for name in decks}}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return base


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--paired", action="store_true", help="stage checked fit and model projects")
    args = parser.parse_args()
    if args.paired:
        print(stage(args.project, args.output))
    else:
        changes = sources(args.project)
        with args.output.open("xb") as stream:
            stream.write(changes[EMIF])
        print(digest(changes[EMIF]))
