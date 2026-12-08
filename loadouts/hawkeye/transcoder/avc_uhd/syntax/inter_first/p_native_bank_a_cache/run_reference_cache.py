#!/usr/bin/env python3
"""Replay exact Sony AU3 Bank A demands with bounded AU0 reference caches."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from stage_cache_model import stage


HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "p_native_shared_refills"
sys.path.insert(0, str(BASE))
from run_shared_bank_a import FRAME_INTERVAL, SCALAR, record, sha256

BASE_SOURCE = BASE / "replay_bank_a.cpp"
BASE_RECEIPT = BASE / "sony-native-p-shared-bank-a.json"
I_RECEIPT = HERE.parent.parent / "native_picture/sony-native-i-picture.json"
SCENARIOS = {
    "isolated": (0, 4), "control": (0, 4), "credits8": (0, 8), "cache32": (32, 4), "cache64": (64, 4),
    "cache128": (128, 4), "cache256": (256, 4), "cache512": (512, 4), "cache256_credits8": (256, 8),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_au0(au0, proof_path, capture):
    proof = json.loads(proof_path.read_text())
    sealed = json.loads(I_RECEIPT.read_text())
    stock = sealed["stock_i420_sha256"]
    sparse = json.loads(SCALAR.read_text())
    require(proof["sealed_native_rtl_receipt_sha256"] == sha256(I_RECEIPT) and
            proof["source_native_access_unit"] == 0 and proof["stock_pixels_fed_to_rtl"] is False and
            proof["source_packet_manifest_sha256"] == sealed["source_packet_manifest_sha256"] and
            sha256(SCALAR) == capture["sparse_receipt_sha256"] and sparse["reference_au0_i420_sha256"] == stock and
            proof["rtl_sources_sha256"] == sealed["rtl_sources_sha256"] and
            proof["native_slice_boundaries"] == sealed["native_slice_boundaries"] and
            any(observation in sealed["observations"] for observation in proof["observations"]) and sha256(au0) == stock,
            "expected the verified native AU0 RTL capture and its matching reference source")
    return stock


def observations(log):
    result = {}
    for row in log.splitlines():
        raw, hits = row.rsplit(" ", 1)
        key, stats = record(raw)
        lines, credits = SCENARIOS[key]
        hits = int(hits)
        require(stats["decoder_reference_beats"] + hits == 1_708_745, "model lost a native logical reference beat")
        stats.update({"cache_lines_per_lane": lines, "reference_credits_per_lane": credits,
                      "cache_data_bytes_all_lanes": 8 * 32 * lines, "exact_local_reference_beats": hits,
                      "bank_reference_beats": stats["decoder_reference_beats"]})
        result[key] = stats
    require(tuple(result) == tuple(SCENARIOS), "model did not report the requested cache comparisons")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("capture", "au0", "au0_proof", "work"):
        parser.add_argument(name, type=lambda argument: Path(argument).resolve())
    parser.add_argument("--cxx", default="c++")
    args = parser.parse_args()
    baseline = json.loads(BASE_RECEIPT.read_text())
    capture = json.loads(args.capture.read_text())
    require(sha256(args.capture) == baseline["capture_manifest_sha256"] and
            sha256(BASE_SOURCE) == baseline["integration_sources_sha256"][BASE_SOURCE.name],
            "expected the exact native trace manifest and baseline scheduler")
    au0 = verify_au0(args.au0, args.au0_proof, capture)
    args.work.mkdir(mode=0o700, parents=True)
    source = args.work / "replay_cache.cpp"
    source.write_text(stage(BASE_SOURCE.read_text()))
    executable = args.work / "replay-cache"
    subprocess.run([args.cxx, "-std=c++20", "-O3", "-Wall", "-Wextra", "-Werror", f"-I{HERE}", source, "-o", executable],
                   check=True, timeout=60)
    results = []
    for profile, sealed in zip(capture["captures"], baseline["observations"], strict=True):
        trace = args.capture.parent / profile["trace"]
        stock_pixels = trace.parent / "decoded-au3.i420"
        require(sha256(trace) == profile["trace_sha256"] == sealed["capture_trace_sha256"] and
                trace.stat().st_size == profile["trace_bytes"] and
                sha256(stock_pixels) == profile["output_i420_sha256"] == sealed["exact_source_raster_sha256"],
                "native traffic trace or its stock-matched RTL pixels changed")
        raw = subprocess.check_output([executable, trace, args.au0, *map(str, profile["cycle_counts_by_vcl"])],
                                      text=True, timeout=180)
        (args.work / f"{trace.parent.name}.log").write_text(raw)
        tested = observations(raw)
        for candidate, expected in (("isolated", "isolated"), ("control", "overlap_throttled")):
            require(all(tested[candidate][key] == value for key, value in sealed["simulated"][expected].items()),
                    f"{candidate} drifted from the sealed baseline replay")
        result = {"profile": profile["memory_profile"], "gap": profile["configured_gap_cycles"],
                  "capture_trace_sha256": profile["trace_sha256"], "capture_pixels_sha256": profile["output_i420_sha256"],
                  "scenarios": tested}
        results.append(result)
        print(f"{trace.parent.name} " + " ".join(f"{name}={value['all_work_cycles']:,}"
                                                   for name, value in tested.items()), flush=True)
    receipt = {"schema": "hawkeye-sony-au3-reference-cache-trace-replay-v1", "mode": "source-trace model",
               "source_native_access_unit": 3, "reference_native_access_unit": 0, "reference_i420_sha256": au0,
               "reference_native_rtl_proof_sha256": sha256(args.au0_proof),
               "capture_manifest_sha256": sha256(args.capture), "baseline_replay_sha256": sha256(BASE_RECEIPT),
               "frame_budget_at_32fps_cycles": FRAME_INTERVAL, "observations": results,
               "sources_sha256": {path.name: sha256(path) for path in
                                  (BASE_SOURCE, source, HERE / "reference_cache.hpp", HERE / "stage_cache_model.py",
                                   Path(__file__))}}
    destination = args.work / "sony-native-p-bank-a-cache.json"
    destination.write_text(json.dumps(receipt, indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
