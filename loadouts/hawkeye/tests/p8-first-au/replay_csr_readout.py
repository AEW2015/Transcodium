#!/usr/bin/env python3
"""Verify exact P8 diagnostic CSR values and hold/ack through real mailbox RTL."""
from argparse import ArgumentParser
import json
from pathlib import Path

from compare import HERE, INVALID_PROFILE, require
from replay import PROJECT, RECIPE_DIRECTORY, digest, subprocess_log, verilator_tool

PROFILE = INVALID_PROFILE + "-csr-relay"
EXPECTED_BASES = {
    INVALID_PROFILE: "b54c3235cb542eeea7b038c1ca6f6ef6c361f7be1ae989105016b250630ac747",
    PROFILE: "467c0a322dbde69a4d9b8bf6dd275cf4457267739c3e00a6deb03bffba5dfc83",
}
UNIT_RTL = ("rtl/support/hawkeye_frame_pkg.sv", "rtl/support/hawkeye_transaction_cdc.sv",
            "rtl/support/hawkeye_jtag_mailbox.sv", "route-rtl/hawkeye_hevc_ingress_trace.sv")


def verify(project, recipes, profile):
    manifest_file = recipes / profile / "manifest.json"
    manifest = json.loads(manifest_file.read_bytes())
    identity = EXPECTED_BASES[profile]
    require(manifest["base_id"] == identity and manifest["boot_persona_id"] == 8, "unexpected P8 build identity")
    names = (*UNIT_RTL, f"{PROJECT}.sv", "prepared/emif/hawkeye_emif_batch.sv", "route-rtl/p8_first_au_trace.sv")
    pins = {name: digest(project / name) for name in names}
    require(all(pin == manifest["source_files"][name] for name, pin in pins.items()), "P8 prepared source hash differs")
    require(identity in (project / f"{PROJECT}.sv").read_text(), "P8 top base differs")
    return {"base_id": identity, "manifest_sha256": digest(manifest_file), "tested_and_binding_sources_sha256": pins}


def run(project, output, binary, environment, top, switches, jobs):
    output.mkdir(parents=True)
    obj = output / "obj"
    source = HERE / "rtl" / f"{top}.sv"
    command = [str(binary), "--binary", "--timing", "--assert", "--top-module", top, "-Wno-fatal",
               "-j", str(jobs), "--Mdir", str(obj), *switches,
               *(str(project / name) for name in UNIT_RTL), str(source)]
    subprocess_log(command, output / "build.log", output, environment)
    transcript = output / "replay.log"
    subprocess_log([str(obj / f"V{top}")], transcript, output, environment)
    return transcript


def markers(transcript, prefix):
    return [line for line in transcript.read_text().splitlines() if line.startswith(prefix)]


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path, help="prepared original first-invalid project")
    parser.add_argument("candidate", type=Path, help="prepared first-invalid CSR relay project")
    parser.add_argument("output", type=Path, help="fresh output directory")
    parser.add_argument("--recipes", type=Path, default=RECIPE_DIRECTORY)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    try:
        control, candidate = args.control.resolve(), args.candidate.resolve()
        pins = [verify(project, args.recipes, profile)
                for project, profile in ((control, INVALID_PROFILE), (candidate, PROFILE))]
        binary, environment = verilator_tool(args.verilator)
        output = args.output.resolve()
        output.mkdir(parents=True)
        transcripts = {}
        for mode, stages in (("instance21-direct", 0), ("instance21-relay", 1)):
            transcripts[mode] = run(candidate, output / mode, binary, environment, "csr_readout_tb",
                                    [f"-GPIPELINE_READOUT={stages}"], args.jobs)
        direct, relay = [markers(transcripts[mode], "CSR_READ ") for mode in ("instance21-direct", "instance21-relay")]
        require(len(direct) == 61 and direct == relay, "instance 21 replies differ")
        require(all(len(markers(transcripts[mode], "CSR_READOUT_PASS")) == 1 for mode in transcripts),
                "instance 21 test did not finish")
        for mode, project in (("instances22-23-control", control), ("instances22-23-candidate", candidate)):
            transcripts[mode] = run(project, output / mode, binary, environment, "csr_readout_controls_tb", [], args.jobs)
        before, after = [sorted(markers(transcripts[mode], "CONTROL_"))
                         for mode in ("instances22-23-control", "instances22-23-candidate")]
        require(len(before) == 58 and before == after, "instance 22 or 23 direct replies differ")
        proof = {"scope": "source-only JTAG scan and mailbox RTL tests",
                 "inputs": pins, "instance21_replies_exact": 61, "instance21_response_clock_cycles": [1, 3],
                 "instance22_replies_exact": 46, "instance23_replies_exact": 10, "instance22_23_response_clock_cycles": 1,
                 "routed_timing_measured": False, "transcript_sha256": {mode: digest(log) for mode, log in transcripts.items()}}
        receipt = output / "result.json"
        receipt.write_text(json.dumps(proof, indent=2, sort_keys=True) + "\n")
        print(receipt)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
