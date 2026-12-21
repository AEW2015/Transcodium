#!/usr/bin/env python3
"""Check the packed chroma arithmetic against original Sony AU3 sample predictions."""

import argparse
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
P_REPLAY = HERE.parent / "p_inter_luma4_remaining"
sys.path.insert(0, str(P_REPLAY))
import test_sony_remaining_p_slice as remaining
from summarize_sony_p_picture import INVENTORY

BASE, RASTER = remaining.BASE, remaining.RASTER
WIDTH, HEIGHT = 1920, 1080
PLANE_BYTES = WIDTH * HEIGHT
ADDRESSES = (*range(24), 231, 239, 240, 277, 3840, 8674, 12000, 16088, 24240, 32399)
SOURCES = (HERE / "avc_uhd_qpel_chroma4.sv", HERE / "qpel_chroma4_tb.cpp")


def partition(kind, x, y):
    if kind == "P_8x8":
        return 2 * (y >= 4) + (x >= 4)
    if kind == "P_L0_L0_16x8":
        return int(y >= 4)
    if kind == "P_L0_L0_8x16":
        return int(x >= 4)
    return 0


def stock_cases(work, stock_file, stock, inventory, addresses=ADDRESSES):
    selection = set(addresses)
    log = work / "selected-source.log"
    with stock_file.open("rb") as source, log.open("xb") as target:
        for line in source:
            marker = remaining.SOURCE_ADDRESS.search(line)
            if marker and any(int(value) in selection for value in marker.groups() if value is not None):
                target.write(line)
    parsed = RASTER.parse_source(log)
    endpoints = {item["last_mb"] for item in inventory["slices"]}
    luma4 = {case["address"] for item in inventory["slices"] for case in item["outside_current_geometry"]}
    for address in addresses:
        if address in luma4:
            case = remaining.third.luma4_case(parsed, stock, address, address in endpoints)
        else:
            case, = RASTER.source_cases(log, stock, address + 1, start=address,
                                         terminating_address=address if address in endpoints else None,
                                         parsed=parsed)
        yield address, case


def vectors(work, stock_file, reference, stock, inventory):
    output = work / "private-stock-chroma4.txt"
    phases, shapes = set(), set()
    replicated_windows = 0
    pixels = reference.read_bytes()
    if len(pixels) != 6 * PLANE_BYTES:
        raise ValueError("expected one contiguous UHD I420 reference")
    with output.open("x") as stream:
        for address, case in stock_cases(work, stock_file, stock, inventory):
            base_x, base_y = 8 * (address % 240), 8 * (address // 240)
            shapes.add(case["name"])
            for plane in (1, 2):
                offset = (3 + plane) * PLANE_BYTES
                for y in range(8):
                    for x in (0, 4):
                        _, _, vx, vy = case["motion"][partition(case["name"], x, y)]
                        dx, fx = divmod(vx, 8)
                        dy, fy = divmod(vy, 8)
                        phases.add((fx, fy))
                        origin_x, origin_y = base_x + x + dx, base_y + y + dy
                        columns = [min(WIDTH - 1, max(0, origin_x + col)) for col in range(5)]
                        rows = [min(HEIGHT - 1, max(0, origin_y + row)) for row in range(2)]
                        replicated_windows += len(set(columns)) < 5 or rows[0] == rows[1]
                        window = bytes(pixels[offset + row * WIDTH + col] for row in rows for col in columns)
                        start = 8 * y + x
                        expected = int.from_bytes(case["pred"][plane][start:start + 4], "little")
                        print(fx, fy, window.hex(), f"{expected:08x}", file=stream)
    return output, sorted(phases), sorted(shapes), replicated_windows


def fixture_arguments(parser):
    for name in ("work", "fixture", "prefix", "reference", "oracle_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")


def checked_source(args):
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    inventory = json.loads(INVENTORY.read_text())
    oracle = json.loads((args.oracle_work / "oracle-source.json").read_text())
    origin = json.loads(RASTER.SPLIT.toprow.SEALED.read_text())
    if (BASE.digest(manifest_path) != origin["packet_manifest_sha256"]
            or BASE.digest(args.reference) != origin["native_reference_i420_sha256"]
            or BASE.digest(args.prefix) != inventory["stock_oracle"]["native_prefix_sha256"]):
        raise ValueError("Sony manifest, original reference or original prefix changed")
    for key in ("ffmpeg_archive_sha256", "native_prefix_sha256"):
        if oracle[key] != inventory["stock_oracle"][key]:
            raise ValueError(f"stock oracle changed {key}")
    return RASTER.stock_rows(args.ffmpeg, args.prefix, manifest, 135), inventory, oracle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    fixture_arguments(parser)
    args = parser.parse_args()
    args.work.mkdir(mode=0o700)
    stock, inventory, oracle = checked_source(args)
    stimulus, phases, shapes, clamped = vectors(
        args.work, args.oracle_work / "p-raster-probe.log", args.reference, stock, inventory)
    del stock
    model = "avc_uhd_qpel_chroma4"
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    environment = run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    object_dir = args.work / "obj"
    with (args.work / "build.log").open("wb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "-j", "1", "-Wall", "--top-module", model,
                        "--Mdir", object_dir, *SOURCES], env=environment(verilator),
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    traces = subprocess.check_output([object_dir / f"V{model}", stimulus], text=True).splitlines()
    checks = {}
    for label, line, expected in zip(("directed", "original_sony_cb_cr"), traces,
                                     (65536, 32 * len(ADDRESSES)), strict=True):
        groups, unstalled, stalled = map(int, line.split())
        if groups != expected or unstalled != expected + 2 or stalled <= unstalled:
            raise ValueError("arithmetic sample or backpressure coverage is incomplete")
        checks[label] = {"groups_per_schedule": groups, "exact_samples_per_schedule": 4 * groups,
                         "unstalled_cycles": unstalled, "stalled_cycles": stalled}
    report = {
        "scope": "Packed four-sample H.264 4:2:0 chroma arithmetic with independently supplied reference windows",
        "hardware_run": False, "source_access_unit": 3, "original_macroblocks": list(ADDRESSES),
        "original_macroblock_types": shapes, "native_eighth_pixel_phases": phases, "directed_eighth_pixel_phases": 64,
        "native_edge_clamped_chroma_windows": clamped, "native_reference_sha256": BASE.digest(args.reference),
        "stock_vectors_sha256": BASE.digest(stimulus), "stock_oracle": oracle, "checks": checks,
        "source_sha256": {path.name: BASE.digest(path) for path in (*SOURCES, Path(__file__))},
    }
    (args.work / "result.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
