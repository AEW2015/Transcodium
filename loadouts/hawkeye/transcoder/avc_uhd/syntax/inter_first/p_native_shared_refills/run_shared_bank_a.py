#!/usr/bin/env python3
"""Measure eight native Sony slice traces competing for a model of Bank A."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
SURFACE = HERE.parents[2] / "surface"
SCALAR = HERE.parent / "p_native_packed_sparse_residual" / "sony-native-p-picture-sparse-residual.json"
PROFILES = {(0, "scalar_control"), (3, "scalar_control"), (3, "ordered_refills")}
SCENARIOS = ("isolated", "decode_shared", "shared_writer", "overlap_scaler", "overlap_scaled_store", "overlap_throttled",
             "fenced_then_scaler")
CLOCK_HZ = 125_000_000
FRAME_INTERVAL = CLOCK_HZ // 32


def sha256(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def record(row):
    name, *numbers = row.split()
    (cycles, decoder_cycles, writer_fence, scaler_reads, scaler_fence, reference_beats, writer_beats, scaler_bursts,
     scaler_beats, scaled_writes, writer_stalls, payload_conflicts, write_peak, *vcls) = map(int, numbers)
    if len(vcls) != 8 or max(vcls) != decoder_cycles or min(vcls) <= 0:
        raise ValueError(f"invalid model result {row}")
    return name, {
        "all_work_cycles": cycles, "decoder_done_cycles": decoder_cycles, "native_write_fence_cycles": writer_fence,
        "scaler_final_read_cycles": scaler_reads, "scaled_write_fence_cycles": scaler_fence, "decoder_reference_beats": reference_beats,
        "native_surface_write_beats": writer_beats, "scaler_read_bursts": scaler_bursts, "scaler_read_beats": scaler_beats,
        "scaled_surface_write_beats": scaled_writes, "writer_chunk_wait_cycles_sum_across_lanes": writer_stalls,
        "command_and_return_payload_conflicts": payload_conflicts, "peak_native_pending_write_beats": write_peak,
        "local_slice_done_cycles": vcls, "bank_payload_bytes": 32 * (reference_beats + writer_beats + scaler_beats + scaled_writes),
        "all_work_interval_fps_at_125mhz": round(CLOCK_HZ / cycles, 6), "cycles_remaining_at_32fps": FRAME_INTERVAL - cycles,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("capture", "work"):
        parser.add_argument(field, type=lambda value: Path(value).resolve())
    parser.add_argument("--cxx", default="c++")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    capture = json.loads(args.capture.read_text())
    if capture["sparse_receipt_sha256"] != sha256(SCALAR) or len(capture["captures"]) != 3 or {
            (profile["configured_gap_cycles"], profile["memory_profile"]) for profile in capture["captures"]} != PROFILES:
        raise ValueError("expected all three verified sparse native profiles")
    surface_store = SURFACE / "sony-i420-store.json"
    scaler_receipt = SURFACE / "sony-i420-scale.json"
    store = json.loads(surface_store.read_text())["observations"]["native-p-stalled"]
    scale = json.loads(scaler_receipt.read_text())["observations"]["native-p-stalled"]
    if (store["exact_aligned_32_byte_writes"], store["peak_pending_responses"], scale["accepted_bursts"],
            scale["responses_retired_before_completion"], scale["peak_pending_bursts"], scale["exact_output_samples"]) != (
            388800, 8, 48600, 388800, 4, 3110400):
        raise ValueError("surface store or scaler contracts changed")
    executable = args.work / "replay-bank-a"
    subprocess.run([args.cxx, "-std=c++20", "-O3", "-Wall", "-Wextra", "-Werror",
                    HERE / "replay_bank_a.cpp", "-o", executable], check=True, timeout=60)
    observations = []
    for profile in capture["captures"]:
        trace = args.capture.parent / profile["trace"]
        if sha256(trace) != profile["trace_sha256"] or trace.stat().st_size != profile["trace_bytes"]:
            raise ValueError("captured native port trace changed")
        rows = subprocess.check_output([executable, trace, *map(str, profile["cycle_counts_by_vcl"])], text=True, timeout=180)
        (args.work / f"{Path(profile['trace']).parent.name}.log").write_text(rows)
        scenarios = dict(record(row) for row in rows.splitlines())
        if tuple(scenarios) != SCENARIOS or scenarios["isolated"]["local_slice_done_cycles"] != profile["cycle_counts_by_vcl"]:
            raise ValueError("traffic model did not reproduce the isolated source timings")
        observations.append({"configured_gap_cycles": profile["configured_gap_cycles"], "memory_profile": profile["memory_profile"],
                             "capture_trace_sha256": profile["trace_sha256"], "exact_source_raster_sha256": profile["output_i420_sha256"],
                             "simulated": scenarios})
        print(f"{profile['memory_profile']} gap {profile['configured_gap_cycles']}: {len(scenarios)} exact-traffic schedules", flush=True)
    receipt = {
        "schema": "hawkeye-sony-au3-shared-bank-a-trace-replay-v1", "result": "PASS", "source_au": 3, "source_vcls": 8,
        "hardware_run": False, "model_clock_hz": CLOCK_HZ, "frame_budget_at_32fps_cycles": FRAME_INTERVAL,
        "capture_manifest_sha256": sha256(args.capture), "native_store_contract_sha256": sha256(surface_store),
        "fenced_scaler_contract_sha256": sha256(scaler_receipt), "assumptions": {
            "native_decoder": "Eight independent slice timelines captured in exact single-instance sparse RTL replay. Preserve captured work, offer stalls, ordered return lags and four-credit dependency. Each native lane's isolated timing is reproduced exactly before introducing arbitration.",
            "bank": "One shared command grant and one shared 32-byte read-return or write-data transfer per cycle. Deterministic round robin with alternating read/write data preference. No DRAM row, refresh, rank or physical Clock Crossing model. Throttled case admits new commands on five of seven cycles.",
            "decoder_writer": "Hypothetical band-level adapter with one filling and one flushing band per slice. Native chunk presentation comes from RTL capture. Local writer accepts a new luma chunk after nine cycles or a chroma chunk after five, and splits intra chroma into four chunks. Shared writer flushes 2,880 aligned beats per band with eight write credits and nine-cycle ordered acknowledgments.",
            "scaler": "Synthetic paced demand from the verified local scaler contract. The modeled scaler issues up to four eight-beat bursts, starting a new burst every 44 cycles based on the measured stalled isolated average. Reads return after 9–13 cycles. Overlap assumes a previous fenced surface at time zero. The fenced case starts scaling the current surface after all native writes retire. Optional materialized output adds one write beat for each four input beats. Reported scaler read fence excludes its final datapath drain and encoder.",
        },
        "surface_store_isolated_stalled_cycles": store["cycles"], "scaler_isolated_stalled_cycles": scale["cycles"],
        "observations": observations,
        "integration_sources_sha256": {name: sha256(HERE / name) for name in
                                        ("run_shared_bank_a.py", "replay_bank_a.cpp", "capture_native_refills.py", "native_refill_trace.sv")},
    }
    result = args.work / "sony-native-p-shared-bank-a.json"
    result.write_text(json.dumps(receipt, indent=2) + "\n")
    print(result)


if __name__ == "__main__":
    main()
