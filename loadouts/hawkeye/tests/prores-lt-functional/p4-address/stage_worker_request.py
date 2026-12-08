#!/usr/bin/env python3
"""Stage the P4 codec request-payload timing cut on the combined HIP deck."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess

from stage import replace
from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks
from stage_hip_capture import BASE, PREPARATIONS


SOURCE = "codec-rtl/prores_frame_decode_worker.sv"
SOURCE_SHA = "4421b9e18bffc80a41d895aa1fcf83a876effca70388df990d01b3b51a0c7c79"
FIT_PREPARATION = "3b55bc17376cab98331b141bcff8a3d512cb305c5ea2edb54e83528a719cbffb"
PACKET_SHA = "9b3af093bdfd980d72c135857e39a3a93b92e2a4134206d9294bf156ec12d451"
DEPENDENCIES = tuple(f"codec-rtl/{module}.sv" for module in (
    "prores_uhd_parser", "prores_coefficients", "prores_idct8_1d", "prores_idct8x8", "prores_plane_decode"
))
BENCH = HERE / "worker_request_tb.sv"
RECEIPT = HERE / "worker-request-comparison.json"


def candidate(original):
    if digest(original) != SOURCE_SHA:
        raise ValueError("expected the exact P4 ProRes decoder worker")
    source = replace(original.decode(), "    always_ff @(posedge clk) begin\n        if (rst) begin",
                     """    // These fields are selected only after an offered request stalls.
    // Sample them independently of downstream ready while the slot is free.
    always_ff @(posedge clk) begin
        if (!request_held) begin
            held_offset <= candidate_offset;
            held_bytes <= candidate_bytes;
            held_is_parser <= choose_parser;
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin""")
    source = replace(source, """                    held_offset <= candidate_offset;
                    held_bytes <= candidate_bytes;
                    held_is_parser <= choose_parser;
""", "")
    return source.encode()


def source_evidence(sources):
    return {name: digest(sources[name]) for name in (SOURCE, *DEPENDENCIES)}


def stage(control, output):
    for project, expected in (("fit-project", FIT_PREPARATION), ("model-project", PREPARATIONS["model-project"])):
        if digest((control / project / "preparation.json").read_bytes()) != expected:
            raise ValueError(f"expected the exact C4 HIP sibling {project}")
    decks = {name: checked_deck(control / name, BASE) for name in ("fit-project", "model-project")}
    fit, fit_sources = decks["fit-project"]
    _, model_sources = decks["model-project"]
    if any(data != model_sources[name] for name, data in fit_sources.items() if name != f"{PROJECT}.qsf"):
        raise ValueError("P4 model and fit sources differ")
    updated = candidate(fit_sources[SOURCE])
    proof = json.loads(RECEIPT.read_text())
    if (proof["sources"] != source_evidence(fit_sources) or proof["candidate_sha256"] != digest(updated) or
            proof["testbench_sha256"] != digest(BENCH.read_bytes()) or proof["packet_sha256"] != PACKET_SHA):
        raise ValueError("the P4 worker request source differs from the directed regression")
    identity = {**fit["base_id_preimage"], "parent": BASE,
                "quartus_qsf_sha256": digest(fit_sources[f"{PROJECT}.qsf"]),
                "p4_worker_request_payload_sha256": digest(updated)}
    print(write_decks(output, decks, {SOURCE: updated}, identity))


def compare(control, packet, output, verilator):
    _, sources = checked_deck(control, BASE)
    original = packet.read_bytes()
    if digest(original) != PACKET_SHA:
        raise ValueError("expected the first original Blackmagic ProRes LT packet")
    output.mkdir()
    stimulus = output / "target.hex"
    stimulus.write_text("\n".join(f"{value:02x}" for value in original) + "\n")
    updated = candidate(sources[SOURCE])
    rtl = output / Path(SOURCE).name
    rtl.write_bytes(updated)
    reference = output / "prores_frame_decode_worker_control.sv"
    reference.write_text(replace(sources[SOURCE].decode(), "module prores_frame_decode_worker #(",
                                 "module prores_frame_decode_worker_control #("))
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    obj = output / "obj"
    with (output / "build.log").open("w") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "-Wno-TIMESCALEMOD",
                        "--top-module", BENCH.stem, "--Mdir", obj, *[control / name for name in DEPENDENCIES],
                        reference, rtl, BENCH], env=environment, stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=240)
    run = subprocess.run([obj / f"V{BENCH.stem}", f"+packet={stimulus}"], cwd=output, text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    (output / "run.log").write_text(run.stdout)
    run.check_returncode()
    rows = [line for line in run.stdout.splitlines() if line.startswith("P4_WORKER_REQUEST_PASS ")]
    if len(rows) != 1:
        raise ValueError("the P4 worker request differential comparison did not finish")
    result = {"scope": "actual ProRes worker, original camera packet, cycle-for-cycle stall and reset comparison",
              "base_id": BASE, "physical_hardware": False, "packet_sha256": digest(original),
              "sources": source_evidence(sources), "candidate_sha256": digest(updated),
              "testbench_sha256": digest(BENCH.read_bytes()), "observed": rows[0]}
    proof = output / "result.json"
    proof.write_text(json.dumps(result, indent=2) + "\n")
    if RECEIPT.exists() and json.loads(RECEIPT.read_text()) != result:
        raise ValueError("the P4 worker request comparison differs from the checked receipt")
    print(proof)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("compare", "stage"))
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--packet", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if args.action == "compare":
        if args.packet is None:
            parser.error("compare requires --packet")
        compare(args.control.resolve(), args.packet.resolve(), args.output.resolve(), args.verilator)
    else:
        stage(args.control.resolve(), args.output.resolve())
