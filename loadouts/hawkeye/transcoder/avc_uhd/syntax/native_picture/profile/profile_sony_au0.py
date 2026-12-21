#!/usr/bin/env python3
"""Attribute native Sony AU0 RTL cycles and check a source-matched CABAC candidate."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import test_sony_native_i_picture as native
from stage_fast_bypass import bypass

SEALED = HERE.parent / "sony-native-i-picture.json"
SOURCE_VECTORS = "bd7ab22c0cbf9302a97d8ea7e82923d9785d53f64083b219850aa9e6abe544ae"
DECODER = "avc_cabac_bin_decoder.sv"
MONITOR = HERE / "au0_cycle_profile.sv"
ENTROPY = ("idle", "init", "type", "pred", "qp", "header", "residual", "terminate_cmd", "terminate_rsp",
           "next_type", "drain", "done")
ARITHMETIC = ("await_start", "initialize", "await_command", "decode_bypass", "renormalize")
BRIDGE = ("idle", "context", "command", "response")
RECONSTRUCTION = ("header", "luma", "chroma", "discard")
MODES = ("decision", "bypass", "terminate", "invalid")
WAIT = ("bypass_commands_with_available_bit", "source_bit_wait_cycles", "header_sink_wait_cycles",
        "coefficient_sink_wait_cycles", "coefficient_input_pause_cycles", "pixel_sink_pause_cycles")
row = native.row


def build(work, verilator, sealed, candidate):
    before = row.stage_row_harness

    def stage(stage_work):
        sources = before(stage_work)
        if candidate == "bypass":
            original, = [path for path in sources if path.name == DECODER]
            row.require(row.digest(original) == sealed["rtl_sources_sha256"][DECODER], "CABAC input changed")
            retimed = stage_work / DECODER
            retimed.write_text(bypass(original.read_text()))
            sources = [retimed if path == original else path for path in sources]
        return [*sources, MONITOR]

    row.stage_row_harness = stage
    try:
        binary, sources = native.build(work, verilator, max(item["macroblocks"] for item in
                                                           sealed["native_slice_boundaries"]), jobs=1)
    finally:
        row.stage_row_harness = before
    permitted = {MONITOR.name, DECODER} if candidate == "bypass" else {MONITOR.name}
    row.require(all(sources.get(name) == expected for name, expected in sealed["rtl_sources_sha256"].items()
                    if name not in permitted) and sources.keys() == sealed["rtl_sources_sha256"].keys() | {MONITOR.name},
                "profile build changed an unrelated verified RTL or driver input")
    return binary, sources


def cycles(path, slices):
    observations = []
    for line, expected in zip(path.read_text().splitlines(), slices, strict=True):
        address, *values = map(int, line.split())
        row.require(address == expected["first_mb"], "profile belongs to an unexpected original slice")
        metrics = {}
        for key, group in (("entropy_phase_cycles", ENTROPY), ("arithmetic_phase_cycles", ARITHMETIC),
                           ("residual_bridge_phase_cycles", BRIDGE), ("reconstruction_phase_cycles", RECONSTRUCTION),
                           ("arithmetic_commands", MODES), ("residual_arithmetic_commands", MODES), ("waits", WAIT)):
            metrics[key] = dict(zip(group, values[:len(group)], strict=True))
            values = values[len(group):]
        counts = metrics["entropy_phase_cycles"]
        row.require(not values and sum(counts.values()) == sum(metrics["arithmetic_phase_cycles"].values()) and
                    sum(counts.values()) == sum(metrics["reconstruction_phase_cycles"].values()) and
                    counts["residual"] == sum(metrics["residual_bridge_phase_cycles"].values()) and
                    metrics["arithmetic_commands"]["terminate"] == expected["macroblocks"] + expected["intra16"],
                    "incomplete or overlapping cycle accounting")
        observations.append({"first_mb": address, **metrics})
    return observations


def run(binary, vectors, work, gap, sealed, candidate):
    work.mkdir(mode=0o700)
    log = work / f"gaps-{gap}.log"
    picture = work / f"rtl-gaps-{gap}.i420"
    with log.open("wb") as output:
        subprocess.run([binary, vectors, str(gap), picture], cwd=work, stdout=output, stderr=subprocess.STDOUT,
                       check=True, timeout=1200)
    slices = sealed["native_slice_boundaries"]
    observed = native.check_capture(work, gap, slices, sealed["stock_i420_sha256"])
    control = next(item for item in sealed["observations"] if item["gap_cycles"] == gap)
    row.require(all(observed[key] == value for key, value in control.items() if key != "slices"),
                "profile changed native pixel or termination coverage")
    telemetry = cycles(work / "au0-cycle-profile.log", slices)
    microcycles = []
    for item, expected in zip(observed["slices"], control["slices"], strict=True):
        elapsed = item["cycles_through_last_pixels"]
        delta = expected["cycles_through_last_pixels"] - elapsed
        row.require(all(item[key] == expected[key] for key in ("first_mb", "last_mb", "macroblocks")),
                    "profile relocated an original slice boundary")
        row.require(delta == 0 if candidate == "control" else delta > 0, "profile changed the wrong model timing")
        microcycles.append(delta)
    return {**observed, "cycles_saved_by_vcl": microcycles,
            "complete_model_cycles": sum(row["cycles_through_last_pixels"] for row in observed["slices"]),
            "profile_by_vcl": telemetry}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "native_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--candidate", choices=("control", "bypass"), default="control")
    parser.add_argument("--gap", action="append", type=int, choices=(0, 3))
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    sealed = json.loads(SEALED.read_text())
    proof = args.native_work / "sony-native-i-picture-reproduction.json"
    exact = json.loads(proof.read_text())
    vectors = args.native_work / "private-picture-vectors.txt"
    row.require(row.digest(vectors) == SOURCE_VECTORS and exact["sealed_native_rtl_receipt_sha256"] == row.digest(SEALED) and
                exact["observations"] == sealed["observations"] and exact["rtl_sources_sha256"] == sealed["rtl_sources_sha256"],
                "expected the exact fresh native AU0 replay vectors and capture receipt")
    args.work.mkdir(mode=0o700, parents=True)
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    binary, compiled = build(args.work, verilator, sealed, args.candidate)
    outcomes = []
    receipt = {"schema": "hawkeye-sony-au0-native-rtl-profile-v1", "candidate": args.candidate,
               "native_au": 0, "sealed_native_receipt_sha256": row.digest(SEALED), "fresh_native_proof_sha256": row.digest(proof),
               "native_vectors_sha256": row.digest(vectors), "compiled_rtl_sha256": compiled, "observations": outcomes,
               "profiling_sources_sha256": {path.name: row.digest(path) for path in
                                            (Path(__file__), MONITOR, HERE / "stage_fast_bypass.py")}}
    output = args.work / "sony-au0-cycle-profile.json"
    for gap in args.gap or (0, 3):
        measured = run(binary, vectors, args.work / f"gap-{gap}", gap, sealed, args.candidate)
        outcomes.append(measured)
        output.write_text(json.dumps(receipt, indent=2) + "\n")
        print(f"{args.candidate} gap {gap}: {measured['complete_model_cycles']:,} cycles, "
              f"{sum(measured['cycles_saved_by_vcl']):,} saved", flush=True)
    print(output)


if __name__ == "__main__":
    main()
