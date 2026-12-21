#!/usr/bin/env python3
"""Decode original Sony P VCL slices with phase-selective four-credit reference reads."""

import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
NATIVE = HERE.parent / "p_native_packed_slice"
sys.path.insert(0, str(NATIVE))
import replay_sony_native_p_packed_slice as native
from stage_packed_credits import stage

BASE, RASTER, whole = native.BASE, native.RASTER, native.whole
BUDGET = 125_000_000 // 32
TIMINGS = ((0, "scalar_control"), (3, "scalar_control"), (3, "ordered_refills"))
CREDIT_RECEIPT = native.QPEL / "qpel-p-reference-credits4-replay.json"
PACKED_CONTROL = NATIVE / "sony-native-p-vcl0-packed-reconstruction.json"


def sources(work, base, rows, predictor):
    compiled = native.extend_sources(work, base, rows, predictor)
    stage(work)
    return compiled


def expected_publications(source):
    addresses = {item["address"] for item in source["intra_macroblocks"]}
    east = {address + 1 for address in addresses if address % 240 != 239}
    below = {address + 240 for address in addresses}
    return 32 * sum(first <= address <= source["last_mb"] and address not in addresses
                    for first, targets in ((source["first_mb"], east), (source["first_mb"], below))
                    for address in targets)


def observations(log, selected, control, profile):
    next_address, cumulative_edges = 0, 0
    started, ended = [], []
    counters = [Counter() for _ in selected]
    intra, edges = {}, {}
    model_cycles = peak = None
    with log.open() as rows:
        for line in rows:
            tag, *fields = line.split()
            values = tuple(map(int, fields))
            if tag == "MODEL_TOTAL":
                model_cycles, peak = values
                continue
            if tag == "NATIVE_RESTART":
                started.append(values)
                continue
            if tag == "NATIVE_TERMINATE":
                ended.append((next_address - 1, *values))
                continue
            if tag == "INTRA_EDGES":
                address, count = values
                BASE.require(count == 64 and address == next_address - 1, "unexpected intra publication boundary")
                edges[address] = count
                continue
            index = len(ended)
            if tag == "INTRA":
                address, samples, slots, causal, stalls, cycles = values
                BASE.require((slots, causal) == (14, 75), "unexpected intra residual or causal coverage")
                intra[address] = {"model_cycles": cycles, "pixel_stall_cycles": stalls}
                counters[index].update(intra_model_cycles=cycles)
            else:
                address, samples, updates, beats, payload, contexts, _, _, _, _, cycles = values
                BASE.require(int(tag) == 3 and payload == 32 * beats, "invalid phase-selective packed read record")
                counters[index].update(prediction_samples=samples, motion_context_commits=updates,
                                       syntax_context_commits=contexts, reference_beats=beats,
                                       reference_payload_bytes=payload, inter_model_cycles=cycles)
            BASE.require(address == next_address and samples == 384, f"missing original MB{next_address}")
            next_address += 1
    expected_starts = [(s["first_mb"], 0, s["first_mb_y"], 0, 0, 9, 510, s["initial_cabac_offset"]) for s in selected]
    expected_ends = []
    for source, scalar in zip(selected, control["slices"][:len(selected)], strict=True):
        cumulative_edges += expected_publications(source)
        expected_ends.append((source["last_mb"], *scalar["positive_terminate_bits_range_offset_bin"],
                              scalar["cabac_payload_bytes_accepted"], cumulative_edges))
    addresses = {item["address"] for source in selected for item in source["intra_macroblocks"]}
    BASE.require(started == expected_starts and ended == expected_ends,
                 f"native VCL starts, positive terminators or drained bytes changed: {started}, {ended}")
    BASE.require(next_address == selected[-1]["last_mb"] + 1 and set(intra) == addresses and
                 edges == {address: 64 for address in addresses if address != 1023}, "incomplete native raster or intra edge publication")
    BASE.require(model_cycles is not None and 1 <= peak <= 4, "missing ordered reference credit evidence")
    if profile == "ordered_refills":
        BASE.require(peak == 4, "ordered refill profile did not consume all four read credits")
    totals = sum(counters, Counter())
    BASE.require(totals["prediction_samples"] == (next_address - len(intra)) * 384 and
                 model_cycles >= totals["inter_model_cycles"] + totals["intra_model_cycles"], "incomplete native pixel or cycle accounting")
    return {"native_macroblocks": next_address, "native_vcl_start_checkpoints": started, "native_vcl_terminate_checkpoints": ended,
            "embedded_intra": intra, "committed_intra_edges": edges, "peak_pending_reference_beats": peak,
            "complete_model_cycles": model_cycles, "cycles_divided_by_uhd_picture_budget": round(model_cycles / BUDGET, 6),
            "totals": dict(totals), "packed_counts_by_slice": [dict(item) for item in counters]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--slices", type=int, choices=range(1, 9), default=1)
    parser.add_argument("--predictor-sources", type=lambda value: Path(value).resolve(), default=native.QPEL)
    parser.add_argument("--predictor-receipt", type=lambda value: Path(value).resolve(), default=CREDIT_RECEIPT)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work
    work.mkdir(mode=0o700, parents=True)
    inventory = json.loads(whole.INVENTORY.read_text())
    oracle = json.loads((args.oracle_work / "oracle-source.json").read_text())
    slices = inventory["slices"][:args.slices]
    rows = sum(source["rows"] for source in slices)
    scalar = whole.summarize()
    previous = json.loads(PACKED_CONTROL.read_text())
    origin = json.loads(RASTER.SPLIT.toprow.SEALED.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    BASE.require(BASE.digest(manifest_path) == origin["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == origin["native_reference_i420_sha256"] and
                 BASE.digest(args.prefix) == inventory["stock_oracle"]["native_prefix_sha256"], "expected verified original camera inputs")
    for key in ("ffmpeg_archive_sha256", "native_prefix_sha256"):
        BASE.require(oracle[key] == inventory["stock_oracle"][key], f"stock oracle changed {key}")
    predictor = tuple(args.predictor_sources / name for name in native.PREDICTOR)
    sealed = json.loads(args.predictor_receipt.read_text())
    BASE.require(sealed["phase_selective_taps"] and all(BASE.digest(path) == sealed["source_sha256"][path.name] for path in predictor),
                 "expected the verified phase-selective four-credit source and receipt")
    stock = RASTER.stock_rows(args.ffmpeg, args.prefix, manifest, whole.ROWS)
    pixels = native.planar_slice(stock, rows)
    first_row = json.loads(RASTER.FIRST_ROW.read_text())
    vectors, intra = whole.fixtures(work, args, manifest, slices, stock, first_row)
    del stock
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    executable, compiled = RASTER.build(work, verilator, first_row["compiled_sources_sha256"], slices[-1]["last_mb"] + 1,
                                       extend_sources=lambda scratch, base: sources(scratch, base, rows, predictor))
    results = []
    for gap, profile in TIMINGS:
        name = f"{profile}-gap-{gap}"
        log = work / f"{name}.log"
        raster = work / f"sony-au3-{name}.i420"
        with log.open("x") as stream:
            subprocess.run([executable, args.reference, vectors, str(gap), raster, profile, *intra],
                           stdout=stream, check=True, timeout=1500)
        result = observations(log, slices, scalar["observations"][int(gap != 0)], profile)
        BASE.require(raster.read_bytes() == pixels, "candidate output differs from independent original I420")
        if args.slices == 1:
            BASE.require(BASE.digest(raster) == previous["stock_slice_i420_sha256"], "candidate VCL0 differs from sealed packed control")
        result.update(configured_gap_cycles=gap, refill_profile=profile, exact_stock_samples=len(pixels),
                      output_i420_sha256=BASE.digest(raster))
        results.append(result)
        print(f"{name} matched {len(pixels)} bytes in {result['complete_model_cycles']} cycles; "
              f"peak {result['peak_pending_reference_beats']} reference beats", flush=True)
    BASE.require(len({item["output_i420_sha256"] for item in results}) == 1, "ordered memory profile changed the output")
    receipt = {
        "schema": "hawkeye-sony-native-p-packed-four-credit-v1", "result": "PASS", "source_access_unit": 3,
        "native_vcl_indices": [item["slice_index"] for item in slices], "output_height": 16 * rows, "output_width": 3840,
        "reference_beat_bytes": 32, "maximum_reference_credits": 4, "phase_selective_taps": True,
        "native_headers_and_coefficients": "One original CABAC instance per replay, through every covered complete source slice",
        "rate_budget": {"assumed_clock_hz": 125_000_000, "target_pictures_per_second": 32, "cycles_per_picture": BUDGET},
        "memory_profiles": {"scalar_control": "Request every gap+1 cycles, one to gap+1 response cycles in order",
                            "ordered_refills": "Ready on five of every seven cycles, nine to thirteen response cycles in order"},
        "source_inventory_sha256": BASE.digest(whole.INVENTORY), "stock_oracle": oracle,
        "reference_au0_i420_sha256": BASE.digest(args.reference), "prior_packed_vcl0_receipt_sha256": BASE.digest(PACKED_CONTROL),
        "packed_predictor_receipt_sha256": BASE.digest(args.predictor_receipt),
        "scalar_picture_proof_components_sha256": scalar["component_receipts_sha256"],
        "private_vectors_sha256": BASE.digest(vectors), "compiled_sources_sha256": compiled, "observations": results,
        "integration_sources_sha256": {path.name: BASE.digest(path) for path in
                                        (Path(__file__), HERE / "stage_packed_credits.py", NATIVE / "stage_native_packed_slice.py")},
    }
    result_name = "vcl0" if args.slices == 1 else "picture" if args.slices == 8 else f"{args.slices}-vcls"
    path = work / f"sony-native-p-{result_name}-credits4.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n")
    print(path)


if __name__ == "__main__":
    main()
