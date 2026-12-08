#!/usr/bin/env python3
"""Run either pinned P8 diagnostic testbench against a prepared Quartus profile."""
from argparse import ArgumentParser
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from compare import (FIXTURE_SHA256, HERE, INVALID_PROFILE, PROFILES, TRACE_PROFILE,
                     compare_model, decode, pinned_fixture, require)

PROJECT = "hawkeye_prores_av1_fit"
RECIPE_DIRECTORY = HERE.parents[1] / "quartus"
BFM_AND_BASE = {
    TRACE_PROFILE: ("first_au_tb.sv", "8cda836b748ff68aa50c9fd2d7aa3cb4bfb0e534184a724fd02407f4aebe3895"),
    INVALID_PROFILE: ("first_invalid_tb.sv", "b54c3235cb542eeea7b038c1ca6f6ef6c361f7be1ae989105016b250630ac747"),
}
SOURCE_NAMES = (
    "rtl/support/hawkeye_frame_pkg.sv",
    "rtl/support/hawkeye_jtag_mailbox.sv",
    "rtl/support/hawkeye_transaction_cdc.sv",
    "prepared/emif/hawkeye_emif_batch.sv",
    "prepared/emif/hawkeye_emif_command_mux.sv",
    "prepared/emif/hawkeye_emif_read_window.sv",
    "prepared/emif/hawkeye_emif_bridge.sv",
    "route-rtl/hawkeye_hevc_ingress_trace.sv",
    "route-rtl/p8_first_au_trace.sv",
)
PIO_SOURCE = (
    "rtl/support/hawkeye_mem_pkg.sv",
    "rtl/support/hawkeye_control_mailbox.sv",
    "rtl/support/hawkeye_host_memory_cdc.sv",
    "rtl/support/hawkeye_host_emif_port.sv",
)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def prepared_files(project, recipe, profile):
    testbench, identity = BFM_AND_BASE[profile]
    manifest_path = recipe / profile / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    require(manifest["base_id"] == identity and manifest["project"] == PROJECT and
            manifest["boot_persona_id"] == 8, "the recipe does not identify the fixed P8 diagnostic")
    require((project / f"{PROJECT}.qpf").is_file() and (project / f"{PROJECT}.qsf").is_file(),
            "use an already prepared HawkEye Quartus project directory")
    sources = manifest["source_files"]
    for name in (*SOURCE_NAMES, f"{PROJECT}.sv"):
        require(digest(project / name) == sources[name], f"prepared profile source differs at {name}")
    return manifest, manifest_path, HERE / "rtl" / testbench


def subprocess_log(command, log_path, output, environment):
    with log_path.open("wb") as log:
        child = subprocess.run(command, cwd=output, env=environment, stdout=log, stderr=subprocess.STDOUT)
    require(child.returncode == 0, f"command failed with exit {child.returncode}; see {log_path}")


def verilator_tool(verilator):
    binary = shutil.which(verilator)
    require(binary is not None, "Verilator was not found; pass --verilator or add it to PATH")
    binary = Path(binary).resolve()
    environment = os.environ.copy()
    runtime = binary.parent.parent / "share/verilator"
    if (runtime / "include").is_dir():
        environment.setdefault("VERILATOR_ROOT", str(runtime))
        executable = binary.with_name("verilator_bin")
        if executable.is_file():
            environment.setdefault("VERILATOR_BIN", os.path.relpath(executable, environment["VERILATOR_ROOT"]))
    return binary, environment


def replay(project, output, profile, recipes, verilator, jobs, reference):
    project, output = project.resolve(), output.resolve()
    manifest, manifest_path, testbench = prepared_files(project, recipes, profile)
    binary, environment = verilator_tool(verilator)
    payload = pinned_fixture()
    output.mkdir(parents=True)
    (output / "fixture.hex").write_text("".join(f"{byte:02x}\n" for byte in payload))
    stub = HERE / "rtl/vjtag_stub.sv"
    arguments = [str(binary), "--binary", "--timing", "--assert", "--top-module", "p8_trace_tb",
                 "--Mdir", str(output / "obj"), "-j", str(jobs), "-Wno-fatal", str(stub),
                 *(str(project / name) for name in SOURCE_NAMES), str(testbench)]
    subprocess_log(arguments, output / "build.log", output, environment)
    transcript = output / "replay.log"
    subprocess_log([str(output / "obj/Vp8_trace_tb")], transcript, output, environment)
    text = transcript.read_text()
    proof = compare_model(text, payload, profile)
    proof.update({"base_id": manifest["base_id"], "fixture_sha256": FIXTURE_SHA256, "profile": profile,
                  "prepared_recipe_sha256": digest(manifest_path), "testbench_sha256": digest(testbench),
                  "jtag_stub_sha256": digest(stub), "replay_sha256": digest(transcript),
                  "simulated_rtl_sha256": {name: manifest["source_files"][name] for name in SOURCE_NAMES}})
    if reference is not None:
        prior = reference.read_text()
        compare_model(prior, payload, TRACE_PROFILE)
        require(decode(text) == decode(prior), "legacy CSR bytes differ from the original first-AU control")
        proof["legacy_reference_sha256"] = digest(reference)
        proof["legacy_reference_csr_words_exact"] = proof["legacy_csr_words"]
    receipt = output / "result.json"
    receipt.write_text(json.dumps(proof, indent=2, sort_keys=True) + "\n")
    print(receipt)


def pio_replay(project, output, recipes, verilator, jobs):
    project, output = project.resolve(), output.resolve()
    manifest, manifest_path, _ = prepared_files(project, recipes, INVALID_PROFILE)
    sources = manifest["source_files"]
    for name in PIO_SOURCE:
        require(digest(project / name) == sources[name], f"prepared PIO source differs at {name}")
    source_names = (SOURCE_NAMES[0], PIO_SOURCE[0], *SOURCE_NAMES[1:], *PIO_SOURCE[1:])
    binary, environment = verilator_tool(verilator)
    testbench, stub = HERE / "rtl/p8_pio_observer_tb.sv", HERE / "rtl/vjtag_stub.sv"
    payload = pinned_fixture()
    output.mkdir(parents=True)
    words = output / "fixture.words"
    words.write_text("".join(f"{int.from_bytes(payload[offset:offset+4], 'little'):08x}\n"
                             for offset in range(0, len(payload), 4)))
    obj = output / "obj"
    arguments = [str(binary), "--binary", "--timing", "--assert", "--top-module", "p8_pio_observer_tb",
                 "--Mdir", str(obj), "-j", str(jobs), "-Wno-fatal", str(stub),
                 *(str(project / name) for name in source_names), str(testbench)]
    subprocess_log(arguments, output / "build.log", output, environment)
    transcript = output / "replay.log"
    subprocess_log([str(obj / "Vp8_pio_observer_tb"), f"+input={words}"], transcript, output, environment)
    report = transcript.read_text()
    runs = re.findall(r"^PIO_OBSERVER_FULL (.+)$", report, re.M)
    retry = re.findall(r"^PIO_OBSERVER_RETRY (.+)$", report, re.M)
    require(len(runs) == 3 and len(retry) == 1 and "P8_PIO_OBSERVER_PASS" in report.splitlines(),
            "the PIO model did not complete all cases")
    cases = [dict(field.split("=", 1) for field in row.split()) for row in runs]
    require(len({case["stored_signature"] for case in cases}) == 1, "stored verification signatures changed")
    proof = {
        "scope": "bounded P8 PIO and Bank A model with injected DDR faults",
        "profile": INVALID_PROFILE,
        "base_id": manifest["base_id"],
        "prepared_recipe_sha256": digest(manifest_path),
        "fixture_sha256": FIXTURE_SHA256,
        "simulated_rtl_sha256": {name: sources[name] for name in source_names},
        "testbench_sha256": digest(testbench),
        "jtag_stub_sha256": digest(stub),
        "replay_sha256": digest(transcript),
        "clean_duplicate_return_collateral_write": cases,
        "rejected_then_retried": dict(field.split("=", 1) for field in retry[0].split()),
    }
    receipt = output / "result.json"
    receipt.write_text(json.dumps(proof, indent=2, sort_keys=True) + "\n")
    print(receipt)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="materialized Quartus project directory")
    parser.add_argument("output", type=Path, help="a new directory for model build and capture")
    parser.add_argument("--profile", choices=PROFILES, required=True)
    parser.add_argument("--recipes", type=Path, default=RECIPE_DIRECTORY,
                        help="directory containing the two Quartus recipes")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--reference-trace", type=Path, help="compare all 672 legacy CSR words with an original model run")
    parser.add_argument("--pio-observer", action="store_true", help="exercise modeled PIO verify and fault boundaries")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    if args.reference_trace is not None and args.profile != INVALID_PROFILE:
        parser.error("--reference-trace applies to the first-invalid model")
    if args.pio_observer and (args.profile != INVALID_PROFILE or args.reference_trace is not None):
        parser.error("--pio-observer requires the first-invalid profile without --reference-trace")
    try:
        if args.pio_observer:
            pio_replay(args.project, args.output, args.recipes, args.verilator, args.jobs)
        else:
            replay(args.project, args.output, args.profile, args.recipes, args.verilator, args.jobs, args.reference_trace)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
