#!/usr/bin/env python3
"""Check a cached context handoff against the sealed Sony AU0 bypass candidate."""

import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
PROFILE = HERE.parent / "profile"
sys.path.insert(0, str(PROFILE))
import profile_sony_au0 as profile
from stage_context_handoff import bridge, entropy

row = profile.row
CONTROL = PROFILE / "sony-au0-cycle-profile-bypass.json"
BRIDGE = "avc_cabac_residual_context.sv"
ENTROPY = "avc_i_row_cross_entropy.sv"
MONITOR = HERE / "au0_context_handoff_profile.sv"


def source_path(name, expected, prior):
    for source in (prior / name, *sorted(profile.native.live.AVC.rglob(name))):
        if source.is_file() and row.digest(source) == expected:
            return source.resolve()
    raise ValueError(f"missing sealed bypass build input {name}")


def build(work, prior, control, verilator):
    sources = []
    for name, expected in control["compiled_rtl_sha256"].items():
        original = source_path(name, expected, prior)
        if name in (BRIDGE, ENTROPY):
            transformed = work / name
            transform = bridge if name == BRIDGE else entropy
            transformed.write_text(transform(original.read_text()))
            sources.append(transformed)
        else:
            sources.append(original)
    sources.append(MONITOR)
    lint = prior / "lint.vlt"
    environment = runpy.run_path(str(profile.native.live.AVC.parents[1] /
                                       "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", work / "obj", "--top-module", row.ROW_TOP, f"-I{row.CABAC}", lint, *sources],
                       stdout=output, stderr=subprocess.STDOUT, env=environment(verilator), check=True, timeout=240)
    return work / "obj" / f"V{row.ROW_TOP}", {path.name: row.digest(path) for path in sources}


def compare_gap(binary, vectors, work, expected, sealed):
    gap = expected["gap_cycles"]
    observed = profile.run(binary, vectors, work, gap, sealed, "context_handoff")
    forward_trace = work / "au0-context-handoff.log"
    added = []
    for row_log, measured, control, elapsed, baseline in zip(
            forward_trace.read_text().splitlines(), observed["profile_by_vcl"], expected["profile_by_vcl"],
            observed["slices"], expected["slices"], strict=True):
        address, forwarded, held, cold = map(int, row_log.split())
        row.require(address == elapsed["first_mb"] == measured["first_mb"] == control["first_mb"],
                    "context handoff trace changed source slice")
        row.require(all(measured[key] == control[key] for key in ("arithmetic_commands", "residual_arithmetic_commands")) and
                    forwarded + held + cold == measured["residual_arithmetic_commands"]["decision"] and
                    forwarded > 0 and cold > 0, "context handoff changed native bins or routing coverage")
        elapsed_cycle = elapsed["cycles_through_last_pixels"]
        saved = baseline["cycles_through_last_pixels"] - elapsed_cycle
        row.require(saved > 0, "context handoff did not reduce the measured original slice time")
        added.append({"first_mb": address, "forwarded_cached_context_reads": forwarded,
                      "cached_reads_held_for_command_ready": held, "cold_reads_registered": cold,
                      "cycles_saved_vs_bypass": saved})
    row.require(len(added) == 8, "incomplete native context handoff coverage")
    original = observed.pop("cycles_saved_by_vcl")
    return {**observed, "cycles_saved_vs_original_by_vcl": original,
            "sealed_bypass_cycles": expected["complete_model_cycles"],
            "cycles_saved_vs_bypass": sum(item["cycles_saved_vs_bypass"] for item in added),
            "context_handoff_by_vcl": added}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "native_work", "bypass_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--gap", action="append", type=int, choices=(0, 3))
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    control = json.loads(CONTROL.read_text())
    local_control = args.bypass_work / "sony-au0-cycle-profile.json"
    proof = args.native_work / "sony-native-i-picture-reproduction.json"
    vectors = args.native_work / "private-picture-vectors.txt"
    row.require(row.digest(local_control) == row.digest(CONTROL) and
                row.digest(proof) == control["fresh_native_proof_sha256"] and
                row.digest(vectors) == control["native_vectors_sha256"],
                "expected the exact sealed bypass build and original native vectors")
    sealed = json.loads(profile.SEALED.read_text())
    row.require(row.digest(profile.SEALED) == control["sealed_native_receipt_sha256"],
                "original native AU0 acceptance changed")
    args.work.mkdir(mode=0o700, parents=True)
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    binary, compiled = build(args.work, args.bypass_work, control, verilator)
    outcomes = []
    receipt = {"schema": "hawkeye-sony-au0-context-handoff-v1", "source_native_access_unit": 0,
               "sealed_bypass_control_sha256": row.digest(CONTROL), "fresh_native_proof_sha256": row.digest(proof),
               "native_vectors_sha256": row.digest(vectors), "bypass_source_inputs_sha256": control["compiled_rtl_sha256"],
               "compiled_rtl_sha256": compiled, "observations": outcomes,
               "integration_sources_sha256": {path.name: row.digest(path) for path in
                                              (Path(__file__), MONITOR, HERE / "stage_context_handoff.py")}}
    destination = args.work / "sony-au0-context-handoff.json"
    for gap in args.gap or (0, 3):
        expected = next(item for item in control["observations"] if item["gap_cycles"] == gap)
        measured = compare_gap(binary, vectors, args.work / f"gap-{gap}", expected, sealed)
        outcomes.append(measured)
        destination.write_text(json.dumps(receipt, indent=2) + "\n")
        print(f"context handoff gap {gap}: {measured['complete_model_cycles']:,} cycles, "
              f"{measured['cycles_saved_vs_bypass']:,} saved vs bypass", flush=True)
    print(destination)


if __name__ == "__main__":
    main()
