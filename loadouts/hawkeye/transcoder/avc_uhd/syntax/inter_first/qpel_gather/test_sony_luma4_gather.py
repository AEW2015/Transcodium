#!/usr/bin/env python3
"""Verify the wide luma gather on original Sony AU3 motion and stock predictions."""

import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "p_inter_luma4_remaining"))
import test_sony_remaining_p_slice as remaining
from summarize_sony_p_picture import INVENTORY

BASE, RASTER = remaining.BASE, remaining.RASTER
ADDRESSES = (*range(24), 210, 231, 239, 240, 277, 3840, 8674, 12000, 16088, 24240, 32399)
SOURCE_FILES = (
    HERE.parent / "qpel" / "avc_uhd_qpel_luma4.sv",
    HERE / "avc_uhd_qpel_luma4_gather.sv",
    HERE / "qpel_luma4_gather_tb.sv",
    HERE / "qpel_luma4_gather_tb.cpp",
)


def scalar_taps(fx, fy):
    def half_taps(hx, hy):
        return (6 if hx == 1 else 1) * (6 if hy == 1 else 1)

    if fx & 1 and fy & 1:
        return 12
    first = half_taps(fx // 2, fy // 2)
    return first + half_taps((fx + 1) // 2, (fy + 1) // 2) if (fx | fy) & 1 else first


def partition(kind, x, y):
    if kind == "P_8x8":
        return 2 * (y >= 8) + (x >= 8)
    if kind == "P_L0_L0_16x8":
        return int(y >= 8)
    if kind == "P_L0_L0_8x16":
        return int(x >= 8)
    return 0


def expected_beats(fixture):
    rows = {}
    misses = 0
    with fixture.open() as stream:
        for line in stream:
            x, y = map(int, line.split()[:2])
            first_x = min(max(x - 2, 0), 3839) // 32
            last_x = min(max(x + 6, 0), 3839) // 32
            for row_offset in range(-2, 4):
                row = min(max(y + row_offset, 0), 2159)
                for word in range(first_x, last_x + 1):
                    key = (row % 8, word % 2)
                    beat = (row, word)
                    if rows.get(key) != beat:
                        rows[key] = beat
                        misses += 1
    return misses


def vectors(work, oracle_work, stock, inventory):
    log = work / "native-p-luma-source.log"
    selection = frozenset(ADDRESSES)
    with (oracle_work / "p-raster-probe.log").open("rb") as source, log.open("xb") as target:
        for line in source:
            marker = remaining.SOURCE_ADDRESS.search(line)
            if marker and any(int(value) in selection for value in marker.groups() if value is not None):
                target.write(line)
    parsed = RASTER.parse_source(log)
    endpoints = {item["last_mb"] for item in inventory["slices"]}
    luma4 = {case["address"] for item in inventory["slices"] for case in item["outside_current_geometry"]}
    output = work / "private-p-luma-gather-vectors.txt"
    phases = set()
    scalar = 0
    layout = []
    with output.open("x") as stream:
        for address in ADDRESSES:
            if address in luma4:
                case = remaining.third.luma4_case(parsed, stock, address, address in endpoints)
            else:
                case, = RASTER.source_cases(log, stock, address + 1, start=address,
                                             terminating_address=address if address in endpoints else None, parsed=parsed)
            base_x, base_y = 16 * (address % 240), 16 * (address // 240)
            for y in range(16):
                for x in range(0, 16, 4):
                    _, _, mv_x, mv_y = case["motion"][partition(case["name"], x, y)]
                    dx, fx = divmod(mv_x, 4)
                    dy, fy = divmod(mv_y, 4)
                    phases.add((fx, fy))
                    scalar += 4 * scalar_taps(fx, fy)
                    first = 16 * y + x
                    pixels = int.from_bytes(case["pred"][0][first:first + 4], "little")
                    print(base_x + x + dx, base_y + y + dy, fx, fy, f"{pixels:08x}", file=stream)
            layout.append({"macroblock": address, "type": case["name"], "motion_qpel": [m[2:] for m in case["motion"]]})
    return output, scalar, sorted(phases), layout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "prefix", "reference", "oracle_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work
    work.mkdir(mode=0o700, parents=True)
    inventory = json.loads(INVENTORY.read_text())
    oracle = json.loads((args.oracle_work / "oracle-source.json").read_text())
    origin = json.loads(RASTER.SPLIT.toprow.SEALED.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    BASE.require(BASE.digest(manifest_path) == origin["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == origin["native_reference_i420_sha256"] and
                 BASE.digest(args.prefix) == inventory["stock_oracle"]["native_prefix_sha256"], "expected verified original inputs")
    for key in ("ffmpeg_archive_sha256", "native_prefix_sha256"):
        BASE.require(oracle[key] == inventory["stock_oracle"][key], f"stock oracle changed {key}")

    stock = RASTER.stock_rows(args.ffmpeg, args.prefix, manifest, 135)
    fixture, scalar, phases, layout = vectors(work, args.oracle_work, stock, inventory)
    predicted_beats = expected_beats(fixture)
    del stock
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    environment = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "build.log").open("xb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "-j", "1", "--Wall", "--top-module", "qpel_luma4_gather_tb",
                        "--Mdir", work / "obj", *SOURCE_FILES], env=environment(verilator),
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=240)
    result = subprocess.run([work / "obj/Vqpel_luma4_gather_tb", args.reference, fixture],
                            check=True, capture_output=True, text=True, timeout=60)
    (work / "gather.log").write_text(result.stdout)
    observations = []
    for line in result.stdout.splitlines():
        gap, groups, samples, beats, cycles, peak, directed, hot, invalidate, retry = map(int, line.split())
        BASE.require(groups == 64 * len(ADDRESSES) and samples == 4 * groups and beats == predicted_beats and
                     directed == 193 and invalidate == retry == 12, "incomplete native or directed gather coverage")
        observations.append({
            "configured_gap_cycles": gap, "native_four_sample_groups": groups, "native_stock_samples_matched": samples,
            "aligned_32_byte_reference_reads": beats, "reference_payload_bytes": beats * 32,
            "modeled_uncached_scalar_tap_reads": scalar, "complete_native_model_cycles": cycles,
            "native_peak_consecutive_window_groups": peak, "directed_groups": directed,
            "directed_peak_consecutive_window_groups": hot, "new_epoch_refill_beats": invalidate, "fault_retry_beats": retry,
        })
    BASE.require([row["configured_gap_cycles"] for row in observations] == [0, 3], "missing packed gather stall schedule")
    receipt = {
        "schema": "hawkeye-sony-native-qpel-luma4-gather-v1", "result": "PASS", "source_access_unit": 3,
        "source_reference_au0_luma_from_i420_sha256": BASE.digest(args.reference),
        "source_inventory_sha256": BASE.digest(INVENTORY), "stock_oracle": oracle,
        "source_motion_and_partitions": layout, "native_luma_phases": phases, "directed_luma_phases": 16,
        "private_stock_vectors_sha256": BASE.digest(fixture), "cache_rows": 8, "beats_per_cache_row": 2,
        "aligned_reference_beat_bytes": 32, "observations": observations,
        "source_files_sha256": {p.name: BASE.digest(p) for p in (*SOURCE_FILES, Path(__file__))},
    }
    path = work / "sony-qpel-luma4-gather.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n")
    print(path)


if __name__ == "__main__":
    main()
