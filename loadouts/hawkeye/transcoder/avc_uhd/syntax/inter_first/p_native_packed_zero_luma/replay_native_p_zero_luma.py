#!/usr/bin/env python3
"""Verify native uncoded 8x8 luma predictor copies in the packed P picture."""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
CREDITS = HERE.parent / "p_native_packed_credits"
sys.path.insert(0, str(CREDITS))
import replay_native_p_packed_credits as credits
from replay_chroma4 import checked_source
from stage_zero_luma import driver, top, worker

BASE, RASTER, whole = credits.BASE, credits.RASTER, credits.whole
MARKER = re.compile(rb"HAWKEYE_P_PICTURE_TRANSFORM (\d+) (\d+) ([01])")


def extend_sources(work, base, predictor):
    sources = credits.sources(work, base, whole.ROWS, predictor)
    worker(work / "avc_uhd_inter_packed_reconstruct_worker.sv")
    top(work / "sony_p_raster_tb.sv")
    driver(work / "sony_p_raster_tb.cpp")
    return sources


def original_uncoded_slots(log, slices):
    transforms = {}
    with log.open("rb") as stream:
        for line in stream:
            match = MARKER.search(line)
            if match:
                address, cbp, transform = map(int, match.groups())
                transforms[address] = (cbp & 15, transform)
    counts = []
    for source in slices:
        intra = {entry["address"] for entry in source["intra_macroblocks"]}
        copied = 0
        for address in range(source["first_mb"], source["last_mb"] + 1):
            if address in intra:
                continue
            pattern, tx8 = transforms.get(address, (0, 0))
            if not pattern or tx8:
                copied += 4 - pattern.bit_count()
        counts.append(copied)
    return counts


def output_schedule(work, executable, args, vectors, intra, indices, expected_copies, gap, profile):
    name = f"{profile}-gap-{gap}"
    raster = work / f"sony-au3-{name}.i420"
    log = work / f"{name}.log"
    profile_log = work / f"{name}-vcl-elapsed.log"
    with log.open("x") as result, profile_log.open("x") as timing:
        subprocess.run([executable, args.reference, vectors, str(gap), raster, profile, *intra],
                       stdout=result, stderr=timing, check=True, timeout=1500)
    per_vcl = []
    with profile_log.open() as timing:
        for line in timing:
            tag, address, cycles, copies = line.split()
            BASE.require(tag == "VCL_ELAPSED", "unexpected per-VCL model timing record")
            per_vcl.append(tuple(map(int, (address, cycles, copies))))
    BASE.require([item[0] for item in per_vcl] == indices and
                 [item[2] for item in per_vcl] == expected_copies, "uncoded luma copy coverage differs across the native slices")
    return raster, log, per_vcl


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work", "baseline"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--predictor-sources", type=lambda value: Path(value).resolve(), default=credits.native.QPEL)
    parser.add_argument("--predictor-receipt", type=lambda value: Path(value).resolve(), default=credits.CREDIT_RECEIPT)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work
    work.mkdir(mode=0o700, parents=True)
    baseline = json.loads(args.baseline.read_text())
    BASE.require(baseline["native_vcl_indices"] == list(range(8)) and
                 baseline["packed_predictor_receipt_sha256"] == BASE.digest(args.predictor_receipt),
                 "expected the same eight-slice packed predictor control")
    stock, inventory, oracle = checked_source(args)
    slices = inventory["slices"]
    expected_copies = original_uncoded_slots(args.oracle_work / "p-raster-probe.log", slices)
    first_row = json.loads(RASTER.FIRST_ROW.read_text())
    vectors, intra = whole.fixtures(work, args, json.loads((args.fixture / "packet_manifest.json").read_text()),
                                   slices, stock, first_row)
    BASE.require(BASE.digest(vectors) == baseline["private_vectors_sha256"], "native picture stimulus changed")
    predictor = tuple(args.predictor_sources / name for name in credits.native.PREDICTOR)
    sealed = json.loads(args.predictor_receipt.read_text())
    BASE.require(sealed["phase_selective_taps"] and all(BASE.digest(path) == sealed["source_sha256"][path.name] for path in predictor),
                 "expected the verified four-credit packed predictor sources")
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    executable, compiled = RASTER.build(work, verilator, first_row["compiled_sources_sha256"], whole.MACROBLOCKS,
                                       extend_sources=lambda scratch, base: extend_sources(scratch, base, predictor))
    scalar = whole.summarize()
    indices = [item["last_mb"] for item in slices]
    results = []
    for (gap, profile), prior in zip(credits.TIMINGS, baseline["observations"], strict=True):
        BASE.require((gap, profile) == (prior["configured_gap_cycles"], prior["refill_profile"]), "control timing profile differs")
        raster, log, timing = output_schedule(work, executable, args, vectors, intra, indices, expected_copies, gap, profile)
        result = credits.observations(log, slices, scalar["observations"][int(gap != 0)], profile)
        BASE.require(raster.read_bytes() == stock and BASE.digest(raster) == prior["output_i420_sha256"],
                     "native uncoded-luma output differs from original pixels or packed control")
        for key in ("prediction_samples", "reference_beats", "reference_payload_bytes", "motion_context_commits", "syntax_context_commits"):
            BASE.require(result["totals"][key] == prior["totals"][key], f"uncoded-luma change altered {key}")
        BASE.require(sum(cycles for _, cycles, _ in timing) == result["complete_model_cycles"] and
                     result["complete_model_cycles"] < prior["complete_model_cycles"], "uncoded-luma copy did not reduce model cycles")
        result.update(configured_gap_cycles=gap, refill_profile=profile, output_i420_sha256=BASE.digest(raster),
                      exact_stock_samples=len(stock), copied_uncoded_luma8_slots=sum(expected_copies),
                      saved_complete_model_cycles=prior["complete_model_cycles"] - result["complete_model_cycles"],
                      complete_model_cycles_by_vcl=[cycles for _, cycles, _ in timing],
                      packed_control_active_cycles_by_vcl=[item["inter_model_cycles"] + item.get("intra_model_cycles", 0)
                                                           for item in prior["packed_counts_by_slice"]])
        results.append(result)
        print(f"{profile} gap {gap}: {len(stock)} exact pixels, {sum(expected_copies)} copies, "
              f"{result['saved_complete_model_cycles']} saved model cycles", flush=True)
    receipt = {
        "schema": "hawkeye-sony-native-p-uncoded-luma-copy-v1", "result": "PASS", "source_access_unit": 3,
        "native_vcl_indices": list(range(8)), "output_width": 3840, "output_height": 2160,
        "packed_four_credit_control_sha256": BASE.digest(args.baseline),
        "packed_predictor_receipt_sha256": BASE.digest(args.predictor_receipt),
        "source_inventory_sha256": BASE.digest(whole.INVENTORY), "stock_oracle": oracle,
        "reference_au0_i420_sha256": BASE.digest(args.reference), "private_vectors_sha256": BASE.digest(vectors),
        "copied_uncoded_luma8_slots_by_vcl": expected_copies, "assumed_uhd_picture_cycle_budget": credits.BUDGET,
        "observations": results, "compiled_sources_sha256": compiled,
        "integration_sources_sha256": {path.name: BASE.digest(path) for path in
                                        (Path(__file__), HERE / "stage_zero_luma.py", CREDITS / "stage_packed_credits.py",
                                         credits.NATIVE / "stage_native_packed_slice.py")},
    }
    path = work / "sony-native-p-picture-zero-luma8.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n")
    print(path)


if __name__ == "__main__":
    main()
