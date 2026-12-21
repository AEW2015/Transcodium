#!/usr/bin/env python3
"""Measure source-native chroma and sparse luma work against the packed P control."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ZERO = HERE.parent / "p_native_packed_zero_luma"
sys.path.insert(0, str(ZERO))
import replay_native_p_zero_luma as zero
from stage_sparse_residual import stage_chroma, stage_driver, stage_top, stage_worker

BASE, RASTER, whole, credits = zero.BASE, zero.RASTER, zero.whole, zero.credits
LEVEL = re.compile(rb"HAWKEYE_NEXT_LEVEL 3 (\d+) ([345]) (\d+) (\d+) (-?\d+)")
METRICS = ("trailing_luma8_scale_positions_skipped", "uncoded_chroma_dc_vectors_skipped", "uncoded_chroma_ac_blocks_bypassed")
TARGET = 4_170_000


def extend_sources(work, base, predictor):
    sources = zero.extend_sources(work, base, predictor)
    source, = [path for path in sources if path.name == "avc_uhd_i16_chroma_reconstruct.sv"]
    chroma = stage_chroma(source, work)
    stage_worker(work / "avc_uhd_inter_packed_reconstruct_worker.sv")
    stage_top(work / "sony_p_raster_tb.sv")
    stage_driver(work / "sony_p_raster_tb.cpp")
    return [*sources, chroma]


def expected_counts(log, slices):
    observed = defaultdict(dict)
    scan_to_raster = BASE.zigzag(8)
    with log.open("rb") as stream:
        for line in stream:
            match = LEVEL.search(line)
            if not match:
                continue
            address, category, block, scan, value = map(int, match.groups())
            if value:
                key = (category, block)
                index = scan_to_raster[scan] if category == 5 else 0
                observed[address][key] = max(observed[address].get(key, -1), index)
    rows = []
    for source in slices:
        intra = {entry["address"] for entry in source["intra_macroblocks"]}
        metrics = [0, 0, 0]
        for address in range(source["first_mb"], source["last_mb"] + 1):
            if address in intra:
                continue
            levels = observed.get(address, {})
            metrics[0] += sum(63 - index for (category, _), index in levels.items() if category == 5)
            metrics[1] += sum((3, dc) not in levels for dc in (49, 50))
            metrics[2] += sum((4, ac) not in levels for ac in (16, 17, 18, 19, 32, 33, 34, 35))
        rows.append(tuple(metrics))
    return rows


def timing_records(path, slices, counts, copies):
    elapsed, residual = {}, {}
    for line in path.read_text().splitlines():
        tag, *columns = line.split()
        address, *values = map(int, columns)
        if tag == "VCL_ELAPSED":
            elapsed[address] = values
        elif tag == "VCL_RESIDUAL":
            residual[address] = values
        else:
            raise ValueError(f"unexpected native residual timing {tag}")
    positions = [s["last_mb"] for s in slices]
    BASE.require(list(elapsed) == list(residual) == positions, "incomplete original VCL cycle records")
    BASE.require([tuple(result) for result in residual.values()] == counts and
                 [result[1] for result in elapsed.values()] == copies, "residual shortcuts differ from the source coefficient inventory")
    return [values[0] for values in elapsed.values()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work", "baseline"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--predictor-sources", type=lambda value: Path(value).resolve(), default=credits.native.QPEL)
    parser.add_argument("--predictor-receipt", type=lambda value: Path(value).resolve(), default=credits.CREDIT_RECEIPT)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    baseline = json.loads(args.baseline.read_text())
    BASE.require(baseline["native_vcl_indices"] == list(range(8)) and
                 baseline["packed_predictor_receipt_sha256"] == BASE.digest(args.predictor_receipt),
                 "expected all eight native slices and the sealed predictor control")
    args.work.mkdir(mode=0o700, parents=True)
    stock, inventory, oracle = zero.checked_source(args)
    slices = inventory["slices"]
    residual = expected_counts(args.oracle_work / "p-raster-probe.log", slices)
    copies = baseline["copied_uncoded_luma8_slots_by_vcl"]
    scalar = whole.summarize()
    first_row = json.loads(RASTER.FIRST_ROW.read_text())
    manifest = json.loads((args.fixture / "packet_manifest.json").read_text())
    vectors, intra = whole.fixtures(args.work, args, manifest, slices, stock, first_row)
    BASE.require(BASE.digest(vectors) == baseline["private_vectors_sha256"], "native source stimulus differs from sealed luma-copy replay")
    predictor = tuple(args.predictor_sources / name for name in credits.native.PREDICTOR)
    reference = json.loads(args.predictor_receipt.read_text())
    BASE.require(reference["phase_selective_taps"] and
                 all(BASE.digest(path) == reference["source_sha256"][path.name] for path in predictor), "expected pinned predictor RTL")
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    executable, compiled = RASTER.build(args.work, verilator, first_row["compiled_sources_sha256"], whole.MACROBLOCKS,
                                       extend_sources=lambda work, base: extend_sources(work, base, predictor))
    control = {(row["configured_gap_cycles"], row["refill_profile"]): row for row in baseline["observations"]}
    results = {}
    for gap, profile in reversed(credits.TIMINGS):
        key = (gap, profile)
        name = f"{profile}-gap-{gap}"
        log = args.work / f"{name}.log"
        timing = args.work / f"{name}-vcl-elapsed.log"
        surface = args.work / f"sony-au3-{name}.i420"
        with log.open("x") as output, timing.open("x") as metrics:
            replay = subprocess.run([executable, args.reference, vectors, str(gap), surface, profile, *intra],
                                    stdout=output, stderr=metrics, timeout=1500)
        if replay.returncode:
            raise ValueError(f"native RTL replay exited with {replay.returncode}\n{timing.read_text()}")
        per_slice = timing_records(timing, slices, residual, copies)
        result = credits.observations(log, slices, scalar["observations"][int(gap != 0)], profile)
        prior = control[key]
        output_hash = BASE.digest(surface)
        BASE.require(surface.read_bytes() == stock and output_hash == prior["output_i420_sha256"], "sparse residual raster differs")
        for metric in ("prediction_samples", "reference_beats", "reference_payload_bytes", "motion_context_commits", "syntax_context_commits"):
            BASE.require(result["totals"][metric] == prior["totals"][metric], f"sparse residual changed {metric}")
        BASE.require(sum(per_slice) == result["complete_model_cycles"] and result["complete_model_cycles"] < prior["complete_model_cycles"],
                     "sparse residual candidate did not reduce measured cycles")
        result.update(configured_gap_cycles=gap, refill_profile=profile, exact_stock_samples=len(stock), output_i420_sha256=output_hash,
                      complete_model_cycles_by_vcl=per_slice, saved_complete_model_cycles=prior["complete_model_cycles"] - sum(per_slice),
                      longest_vcl_model_cycles=max(per_slice), longest_vcl_index=per_slice.index(max(per_slice)),
                      longest_vcl_below_4170000=max(per_slice) < TARGET)
        results[key] = result
        print(f"{name}: {len(stock)} exact bytes, {sum(per_slice)} cycles, longest VCL {max(per_slice)} cycles", flush=True)
    receipt = {
        "schema": "hawkeye-sony-native-p-sparse-residual-v1", "result": "PASS", "source_access_unit": 3,
        "native_vcl_indices": list(range(8)), "output_width": 3840, "output_height": 2160,
        "target_longest_ordered_refill_vcl_cycles": TARGET,
        "control_zero_luma_receipt_sha256": BASE.digest(args.baseline), "packed_predictor_receipt_sha256": BASE.digest(args.predictor_receipt),
        "source_inventory_sha256": BASE.digest(whole.INVENTORY), "stock_oracle": oracle,
        "reference_au0_i420_sha256": BASE.digest(args.reference), "private_vectors_sha256": BASE.digest(vectors),
        "uncoded_luma8_copies_by_vcl": copies,
        "sparse_residual_activity_by_vcl": [dict(zip(METRICS, row, strict=True)) for row in residual],
        "sparse_residual_activity_totals": dict(zip(METRICS, map(sum, zip(*residual, strict=True)), strict=True)),
        "observations": [results[key] for key in credits.TIMINGS], "compiled_sources_sha256": compiled,
        "integration_sources_sha256": {path.name: BASE.digest(path) for path in
                                        (Path(__file__), HERE / "stage_sparse_residual.py", ZERO / "stage_zero_luma.py")},
    }
    output = args.work / "sony-native-p-picture-sparse-residual.json"
    output.write_text(json.dumps(receipt, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
