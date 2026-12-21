#!/usr/bin/env python3
"""Check the ordered Bank A cache against every native Sony AU3 reference beat."""

import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from run_reference_cache import BASE_RECEIPT, HERE, require, sha256, verify_au0


TOP = "avc_bank_a_reference_cache"
SOURCES = (f"{TOP}.sv", "reference_cache_tb.cpp")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("capture", "au0", "au0_proof", "work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    baseline = json.loads(BASE_RECEIPT.read_text())
    require(sha256(args.capture) == baseline["capture_manifest_sha256"], "unexpected native source capture manifest")
    capture = json.loads(args.capture.read_text())
    stock = verify_au0(args.au0, args.au0_proof, capture)
    profile, = [entry for entry in capture["captures"] if entry["memory_profile"] == "ordered_refills"]
    trace = args.capture.parent / profile["trace"]
    require(sha256(trace) == profile["trace_sha256"] and trace.stat().st_size == profile["trace_bytes"] and
            sha256(trace.parent / "decoded-au3.i420") == profile["output_i420_sha256"],
            "native source trace or stock-matched reconstruction changed")

    args.work.mkdir(mode=0o700, parents=True)
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    packaged_env = runpy.run_path(str(HERE.parents[4] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (args.work / "build.log").open("wb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-j", "1", "--top-module", TOP,
                        "--Mdir", args.work / "obj", *(HERE / src for src in SOURCES)],
                       stdout=log, stderr=subprocess.STDOUT, env=packaged_env(verilator), check=True, timeout=180)

    executable = args.work / "obj" / f"V{TOP}"
    observations = []
    for schedule in ("ready", "backpressured"):
        raw = subprocess.check_output([executable, trace, args.au0, "1" if schedule == "backpressured" else "0"],
                                      text=True, timeout=600)
        (args.work / f"native-{schedule}.log").write_text(raw)
        *lanes, summary = [list(map(int, line.split())) for line in raw.splitlines()]
        logical, physical, exact_returns, credits, bank_stalls, response_stalls, cycles = summary
        require(len(lanes) == 8 and [lane[0] for lane in lanes] == list(range(8)) and
                sum(lane[1] for lane in lanes) == logical == exact_returns == profile["reference_beats"] and
                sum(lane[2] for lane in lanes) == physical and 0 < physical < logical and credits == 4,
                "native RTL traffic coverage differs")
        observations.append({"schedule": schedule, "logical_aligned_reference_beats": logical,
                             "physical_bank_a_beats": physical, "local_cache_beats": logical - physical,
                             "exact_return_beats": exact_returns, "exact_reference_bytes": 32 * exact_returns,
                             "peak_allocated_read_credits": credits,
                             "bank_ar_stall_cycles": bank_stalls, "lane_response_stall_cycles": response_stalls,
                             "serial_wire_replay_cycles": cycles, "vcls": [
                                 {"vcl": lane, "logical": count, "bank": reads, "cycles": elapsed}
                                 for lane, count, reads, elapsed in lanes]})
        print(f"{schedule}: {exact_returns:,} exact read returns, {logical - physical:,} cache hits", flush=True)

    receipt = {"schema": "hawkeye-sony-au3-native-bank-a-reference-cache-rtl-v1", "result": "PASS",
               "scope": "one instance, each original Sony AU3 slice stream in order, independent wire stalls",
               "cache_data": {"lanes_modeled": 8, "lines_per_lane": 64, "data_bits_per_line": 256,
                              "logical_data_bits_per_lane": 16_384, "logical_data_bits_all_lanes": 131_072},
               "source_native_access_unit": 3, "reference_native_access_unit": 0,
               "reference_i420_sha256": stock, "reference_native_rtl_proof_sha256": sha256(args.au0_proof),
               "native_ordered_trace_sha256": profile["trace_sha256"],
               "native_stock_matched_i420_sha256": profile["output_i420_sha256"],
               "directed_checks": ["retain same generation across idle", "drain before generation transition",
                                   "refetch new pixels after generation transition", "avoid caching failed read",
                                   "reject unaligned reference address", "hold request and response while stalled"],
               "observations": observations,
               "sources_sha256": {name: sha256(HERE / name) for name in (*SOURCES, Path(__file__).name)}}
    destination = args.work / "sony-native-p-bank-a-cache-rtl.json"
    destination.write_text(json.dumps(receipt, indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
