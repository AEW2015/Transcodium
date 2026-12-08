#!/usr/bin/env python3
"""Replay the exact passive V2 observer and held instance-21 CSR endpoint."""
from argparse import ArgumentParser
import json
from pathlib import Path

from compare import FIXTURE_SHA256, HERE, INVALID_PROFILE, pinned_fixture, require
from replay import PIO_SOURCE, PROJECT, RECIPE_DIRECTORY, SOURCE_NAMES, digest, subprocess_log, verilator_tool
from replay_csr_readout import markers, run as run_scan
from replay_observer_retime import CASES, run_case, score

PROFILE = "hevc-avc-1080p-first-invalid-csr-relay-held-v3"
BASES = {INVALID_PROFILE: "b54c3235cb542eeea7b038c1ca6f6ef6c361f7be1ae989105016b250630ac747",
         PROFILE: "d2a290b166ca466669752f5a05590ad324cd6133a3a889f1a64f342e614d9158"}


def verify(project, recipes, profile):
    manifest_file = recipes / profile / "manifest.json"
    manifest = json.loads(manifest_file.read_bytes())
    require(manifest["base_id"] == BASES[profile] and manifest["boot_persona_id"] == 8 and
            manifest["project"] == PROJECT, "wrong P8 project identity")
    expected = manifest["source_files"]
    names = (*SOURCE_NAMES, *PIO_SOURCE, f"{PROJECT}.sv", f"{PROJECT}.qpf")
    pins = {name: digest(project / name) for name in names}
    require(all(checksum == expected[name] for name, checksum in pins.items()), "prepared P8 source differs")
    require((project / f"{PROJECT}.qsf").is_file() and BASES[profile] in (project / f"{PROJECT}.sv").read_text(),
            "expected the exact materialized profile")
    return {"base_id": BASES[profile], "recipe_sha256": digest(manifest_file), "simulated_source_sha256": pins}


def read_offer(project, output, tool, environment, jobs):
    output.mkdir()
    obj = output / "obj"
    source = project / "prepared/emif/hawkeye_emif_read_window.sv"
    tb = HERE / "rtl/read_accept_tb.sv"
    command = [str(tool), "--binary", "--timing", "--assert", "-Wno-fatal", "--top-module", "read_accept_tb",
               "--Mdir", str(obj), "-j", str(jobs), str(source), str(tb)]
    subprocess_log(command, output / "build.log", output, environment)
    transcript = output / "replay.log"
    subprocess_log([str(obj / "Vread_accept_tb")], transcript, output, environment)
    return transcript


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path, help="prepared original first-invalid project")
    parser.add_argument("candidate", type=Path, help="prepared passive-held V3 project")
    parser.add_argument("output", type=Path, help="fresh output directory")
    parser.add_argument("--recipes", type=Path, default=RECIPE_DIRECTORY)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    try:
        control, candidate = [value.resolve() for value in (args.control, args.candidate)]
        pins = [verify(path, args.recipes, profile)
                for path, profile in ((control, INVALID_PROFILE), (candidate, PROFILE))]
        tool, environment = verilator_tool(args.verilator)
        exact_fixture = pinned_fixture()
        output = args.output.resolve()
        output.mkdir(parents=True)
        observed = [{case: run_case(project, output / mode / case, exact_fixture, tool, environment,
                                    args.jobs, case, stages) for case in CASES}
                    for project, mode, stages in ((control, "control", 0), (candidate, "candidate", 2))]
        proof = score(observed, exact_fixture)
        direct = run_scan(candidate, output / "csr-direct-control", tool, environment,
                          "csr_readout_tb", ["-GPIPELINE_READOUT=0"], args.jobs)
        held = run_scan(candidate, output / "csr-held", tool, environment, "csr_held_readout_tb", [], args.jobs)
        matching = markers(held, "CSR_READ ")
        require(len(matching) == 61 and matching == markers(direct, "CSR_READ "), "held CSR reply differs")
        require(markers(held, "CSR_HELD_RESET_PASS") == ["CSR_HELD_RESET_PASS canceled=1"] and
                markers(held, "CSR_READOUT_PASS") == ["CSR_READOUT_PASS addresses=61 target_latency=5 stable_edges=3"],
                "held-data or reset protocol differs")
        admitted = read_offer(candidate, output / "registered-packet-offer", tool, environment, args.jobs)
        require(markers(admitted, "P8_V2_REGISTERED_OFFER_PASS") ==
                ["P8_V2_REGISTERED_OFFER_PASS requests=6 sampled=3 reads=4 returned=6 decode_errors=2"],
                "registered AR classification or functional reads changed")
        proof.update(scope="source-only P8 observer, registered offer and JTAG held reply", inputs=pins,
                     fixture_sha256=FIXTURE_SHA256, held_csr_replies_exact=61, target_response_cycles=5,
                     held_payload_capture_cycles=3, reset_canceled_replies=1, added_fault_record_visibility_cycles=1,
                     routed_timing_measured=False, optional_sdc_applied=False,
                     observer_transcripts_sha256=[{name: digest(path) for name, path in run.items()} for run in observed],
                     extra_transcripts_sha256={"csr_direct": digest(direct), "csr_held": digest(held), "ar_offer": digest(admitted)})
        receipt = output / "result.json"
        receipt.write_text(json.dumps(proof, indent=2, sort_keys=True) + "\n")
        print(receipt)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
