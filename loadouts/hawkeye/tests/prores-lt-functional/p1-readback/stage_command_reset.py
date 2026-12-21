#!/usr/bin/env python3
"""Stage and test local reset release for the P1 native Bank A command queue."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess

from stage_tx_priority import digest, replace


HERE = Path(__file__).resolve().parent
PARENT = "05d227a761f1c699a6665f58958d925efaddd69a33fd078e8f01729eed557bf7"
SOURCE = "prepared/emif/hawkeye_codec_emif.sv"
CONTROL_SHA = "6b6f5015fd8b9ff3cb9b02bc1b1583b3b4d23b0c828b2a8f9c62071a9bb55dd5"
BUFFER = "prepared/emif/hawkeye_pr_read_buffer.sv"
TOP = "hawkeye_prores_av1_fit.sv"
QSF = "hawkeye_prores_av1_fit.qsf"
BEGIN = "    // Registered free space keeps native HMC ready out of the bridge's"
END = "    assign a_idle = "
TESTBENCH = HERE / "command_reset_tb.sv"


def candidate(original, local_calibration=False):
    if digest(original) != CONTROL_SHA:
        raise ValueError("expected the exact P1 Bank A EMIF wrapper")
    source = original.decode()
    anchor = """    hawkeye_pr_read_buffer #(.WIDTH(321)) a_native_commands (
        .clk(a_memory_clk), .reset_n(a_memory_reset_n),"""
    update = """    // Hold the queue's handshakes until two Bank A clocks after reset.
    (* preserve, dont_merge,
       altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \\"FORCED IF ASYNCHRONOUS\\"" *)
    logic [1:0] a_command_reset_release;
    always_ff @(posedge a_memory_clk or negedge a_memory_reset_n) begin
        if (!a_memory_reset_n) a_command_reset_release <= '0;
        else a_command_reset_release <= {a_command_reset_release[0], 1'b1};
    end
    hawkeye_pr_read_buffer #(.WIDTH(321)) a_native_commands (
        .clk(a_memory_clk), .reset_n(a_command_reset_release[1]),"""
    source = replace(source, anchor, update)
    if local_calibration:
        source = replace(source, "    wire a_command_valid, a_command_empty, a_launch_write;",
                         "    wire a_command_valid, a_command_empty, a_launch_write, a_command_calibrated;")
        source = replace(source, "        .calibrated(a_memory_ready),",
                         "        .calibrated(a_command_calibrated),")
        source = replace(source, "    hawkeye_pr_read_buffer #(.WIDTH(321)) a_native_commands (",
                         "    assign a_command_calibrated = a_command_reset_release[1] && a_cal_success && !a_cal_failed;\n"
                         "    hawkeye_pr_read_buffer #(.WIDTH(321)) a_native_commands (")
        source = replace(source, ".output_valid(a_command_valid), .output_ready(a_memory_ready && a_amm_ready),",
                         ".output_valid(a_command_valid), .output_ready(a_command_calibrated && a_amm_ready),")
    return source.encode()


def directed_fragment(source):
    source = source.decode()
    start = source.index(BEGIN)
    end = source.index(END, start)
    return source[start:end]


def compare(control, output, tool, local_calibration=False):
    original = (control / SOURCE).read_bytes()
    updated = candidate(original, local_calibration)
    bench = TESTBENCH.read_bytes()
    if local_calibration:
        include = '    `include "p1_command_queue.svh"'
        bench = replace(bench.decode(), include,
                        "    wire a_cal_success = calibrated;\n"
                        "    wire a_cal_failed = 0;\n"
                        "    wire a_command_calibrated;\n" + include).encode()
    buffer = (control / BUFFER).read_bytes()
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    output.mkdir()
    testbench = output / TESTBENCH.name
    testbench.write_bytes(bench)
    observed = {}
    for local, (name, source) in enumerate((("control", original), ("candidate", updated))):
        work = output / name
        work.mkdir()
        fragment = work / "p1_command_queue.svh"
        fragment.write_text(directed_fragment(source))
        obj = work / "obj"
        with (work / "build.log").open("w") as log:
            subprocess.run([tool, "--binary", "--timing", "--assert", "-Wno-TIMESCALEMOD", "-j", "2", f"-I{work}",
                            f"-GLOCAL_RELEASE=1'b{local}", "--top-module", "command_reset_tb", "--Mdir", obj,
                            control / BUFFER, testbench], env=environment, stdout=log, stderr=subprocess.STDOUT,
                           check=True, timeout=180)
        transcript = subprocess.check_output([obj / "Vcommand_reset_tb"], text=True, timeout=30)
        (work / "run.log").write_text(transcript)
        marker = (f"P1_COMMAND_RESET_PASS release_edges={2 * local} immediate_assert=1 warm_flush=2 "
                  "ordered_commands=3 backpressure=1")
        if transcript.splitlines().count(marker) != 1:
            raise ValueError(f"{name} did not pass the native command reset regression")
        observed[name] = marker
    return {"scope": "P1 native Bank A command queue reset release, Verilator directed comparison",
            "base_id": PARENT, "physical_hardware": False, "control_sha256": digest(original),
            "candidate_sha256": digest(updated), "buffer_sha256": digest(buffer), "testbench_sha256": digest(bench),
            "observed": observed}


def directed_receipt(local_calibration):
    return HERE / ("command-calibration-comparison.json" if local_calibration else "command-reset-comparison.json")


def stage(control, output, local_calibration=False):
    verify = run_path(str(HERE.parent / "audit_timing.py"))["verify_sources"]
    preparation = {}
    for kind in ("fit-project", "model-project"):
        deck = control / kind
        if verify(deck, "p1") != PARENT:
            raise ValueError("expected the routed P1 registered BAR and duplicate-check candidate")
        preparation[kind] = json.loads((deck / "preparation.json").read_text())
    source = candidate((control / "fit-project" / SOURCE).read_bytes(), local_calibration)
    proof = json.loads(directed_receipt(local_calibration).read_text())
    for kind in preparation:
        if digest((control / kind / BUFFER).read_bytes()) != proof["buffer_sha256"] or (
                digest((control / kind / SOURCE).read_bytes()) != CONTROL_SHA):
            raise ValueError("command-reset source or buffer differs between the checked model and fit")
    source_hash = digest(source)
    if source_hash != proof["candidate_sha256"]:
        raise ValueError("command-reset stage differs from the directed regression")
    identity = {"parent": PARENT, "p1_command_reset_source_sha256": source_hash}
    base = digest(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode())
    output.mkdir()
    for kind, prep in preparation.items():
        for relative, expected in prep["direct_files"].items():
            data = (control / kind / relative).read_bytes()
            if relative == QSF and digest(data) != expected:
                data = b"".join(line for line in data.splitlines(keepends=True)
                                if not line.startswith(b"set_global_assignment -name LAST_QUARTUS_VERSION "))
            elif relative == SOURCE:
                data = source
            elif relative == TOP:
                data = replace(data.decode(), PARENT, base).encode()
            target = output / kind / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            prep["direct_files"][relative] = digest(data)
        prep.update(expected_base_id=base, predecessor_base_id=PARENT, base_id_preimage=identity)
        (output / kind / "preparation.json").write_text(json.dumps(prep, indent=2) + "\n")
    print(base)


def verify_model(root, output):
    project = root / "model-project"
    prep = (project / "preparation.json").read_bytes()
    manifest = json.loads(prep)
    identity = manifest["base_id_preimage"]
    base = manifest["expected_base_id"]
    source_hash = digest((project / SOURCE).read_bytes())
    if (identity["parent"] != PARENT or identity["p1_command_reset_source_sha256"] != source_hash or
            manifest["direct_files"][SOURCE] != source_hash or
            digest(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()) != base):
        raise ValueError("the queue release source differs from the P1 candidate identity")
    replay = root / "board-top-replay"
    receipt = (replay / "result.json").read_bytes()
    result = json.loads(receipt)
    if (result["base_id"] != base or result["candidate_preparation_sha256"] != digest(prep) or
            result["frames"] != 6 or result["fps_first_to_last"] <= 30 or result["misses_50ms"] != 0):
        raise ValueError("the original-camera model differs from the local command release candidate")
    register = r"\b\w*__DOT__ddr__DOT__a_command_reset_release;"
    if not any(re.search(register, header.read_text()) for header in (replay / "obj").glob("V*.h")):
        raise ValueError("the P1 model did not elaborate the Bank A command queue release register")
    evidence = {"base_id": base, "source": SOURCE, "source_sha256": source_hash,
                "register": "ddr|a_command_reset_release", "model_result_sha256": digest(receipt)}
    with output.open("x") as stream:
        stream.write(json.dumps(evidence, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("compare", "stage", "verify-model"))
    parser.add_argument("control", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--local-calibration", action="store_true", help="also use local reset release for the command gates")
    args = parser.parse_args()
    if args.action == "stage":
        stage(args.control, args.output, args.local_calibration)
    elif args.action == "verify-model":
        verify_model(args.control, args.output)
    else:
        tool = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
        receipt = compare(args.control, args.output, tool, args.local_calibration)
        result = args.output / "result.json"
        result.write_text(json.dumps(receipt, indent=2) + "\n")
        if receipt != json.loads(directed_receipt(args.local_calibration).read_text()):
            raise ValueError("command reset differs from the checked regression")
        print(result)
