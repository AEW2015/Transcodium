#!/usr/bin/env python3
"""Check idle data capture in C8's Bank A native command staging buffer."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, replace, write_decks
from test_c2h_burst_width import C8


BUFFER = "prepared/emif/hawkeye_pr_read_buffer.sv"
EMIF = "prepared/emif/hawkeye_codec_emif.sv"
BENCH = HERE / "native_command_capture_tb.sv"


def change(sources):
    capture = replace(sources[BUFFER].decode(), """            if (push && !write_bank) head <= input_payload;
            if (push && write_bank) spare <= input_payload;""", """            // A free parity bank can sample privately before a valid command.
            // Only push publishes the bank through the occupancy and parity state.
            if ((CAPTURE_IDLE_DATA ? occupied < 2 : push) && !write_bank) head <= input_payload;
            if ((CAPTURE_IDLE_DATA ? occupied < 2 : push) && write_bank) spare <= input_payload;""")
    emif = replace(sources[EMIF].decode(), "hawkeye_pr_read_buffer #(.WIDTH(321)) a_native_commands (",
                   "hawkeye_pr_read_buffer #(.WIDTH(321), .PARITY_STORAGE(1'b1), .CAPTURE_IDLE_DATA(1'b1)) a_native_commands (")
    return {BUFFER: capture.encode(), EMIF: emif.encode()}


def compare(control, output, verilator):
    _, sources = checked_deck(control, C8)
    updated = change(sources)
    helper = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](verilator)
    environment = helper["verilator_environment"](tool)
    output.mkdir()
    old, new = output / "control.sv", output / "candidate.sv"
    old.write_text(replace(sources[BUFFER].decode(), "module hawkeye_pr_read_buffer #(",
                           "module hawkeye_pr_read_buffer_control #("))
    new.write_bytes(updated[BUFFER])
    top = "native_command_capture_tb"
    obj = output / "obj"
    with (output / "build.log").open("wb") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "-Wno-fatal", "--top-module", top,
                        "--Mdir", obj, old, new, BENCH], env=environment, stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=180)
    replay = output / "replay.log"
    with replay.open("wb") as log:
        subprocess.run([obj / f"V{top}"], env=environment, stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=30)
    transcript = replay.read_text()
    coverage, = re.findall(r"^NATIVE_COMMAND_CAPTURE_PASS (.+)$", transcript, re.M)
    checks = {key: int(value) for key, value in re.findall(r"([a-z_]+)=(\d+)", coverage)}
    receipt = {"scope": "C8 Bank A native command queue cycle-equivalence with randomized stalls and reset",
               "physical_hardware": False, "base_id": C8, "width_bits": 321,
               "parent_sources_sha256": {name: digest(sources[name]) for name in updated},
               "updated_sources_sha256": {name: digest(data) for name, data in updated.items()},
               "testbench_sha256": digest(BENCH.read_bytes()), "checks": checks}
    (output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(output / "result.json")


def checked_command_changes(fit, proof):
    updated = change(fit)
    source_hashes = {name: digest(data) for name, data in updated.items()}
    if (proof["base_id"] != C8 or proof["testbench_sha256"] != digest(BENCH.read_bytes())
            or proof["parent_sources_sha256"] != {name: digest(fit[name]) for name in updated}
            or proof["updated_sources_sha256"] != source_hashes or proof["checks"]["pops"] < 1000
            or proof["checks"]["flushes"] < 10):
        raise ValueError("321-bit command buffer proof does not bind the candidate")
    return updated, {"bank_a_native_command_capture_sha256": source_hashes}


def stage(control, receipt, output):
    proof = json.loads(receipt.read_text())
    decks = {name: checked_deck(control / name, C8) for name in ("model-project", "fit-project")}
    fit_plan, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if set(model) != set(fit) or any(fit[name] != model[name] for name in fit if name != f"{PROJECT}.qsf"):
        raise ValueError("C8 fit and model RTL differ")
    updated, identity_fields = checked_command_changes(fit, proof)
    identity = {**fit_plan["base_id_preimage"], "parent": C8, **identity_fields}
    print(write_decks(output, decks, updated, identity))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    test = actions.add_parser("compare")
    candidate = actions.add_parser("stage")
    for command, names in ((test, ("control", "output")), (candidate, ("control", "receipt", "output"))):
        for name in names:
            command.add_argument(name, type=lambda value: Path(value).resolve())
    test.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if args.action == "compare":
        compare(args.control, args.output, args.verilator)
    else:
        stage(args.control, args.receipt, args.output)
