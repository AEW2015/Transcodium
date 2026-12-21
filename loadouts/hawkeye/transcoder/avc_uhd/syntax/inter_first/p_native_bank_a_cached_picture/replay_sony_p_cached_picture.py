#!/usr/bin/env python3
"""Replay original Sony AU3 through the cached packed reconstruction path."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
CACHE = HERE.parent / "p_native_bank_a_cache"
CACHE_RTL = CACHE / "avc_bank_a_reference_cache.sv"
WRAPPER = HERE / "avc_p_packed_cached_predictor.sv"
SPARSE = HERE.parent / "p_native_packed_sparse_residual"
SEALED = SPARSE / "sony-native-p-picture-sparse-residual.json"
I_PICTURE = HERE.parents[1] / "native_picture/sony-native-i-picture.json"
sys.path.insert(0, str(SPARSE))
import replay_native_p_sparse_residual as sparse
from stage_cached_picture import driver, top

BASE, RASTER, whole, credits = sparse.BASE, sparse.RASTER, sparse.whole, sparse.credits


def cached_sources(work, sources, predictor, sealed):
    compiled = sparse.extend_sources(work, sources, predictor)
    original = dict(sealed["compiled_sources_sha256"])
    for path in compiled:
        BASE.require(BASE.digest(path) == original.pop(path.name), f"original sparse reconstruction input changed: {path.name}")
    BASE.require(set(original) == {"avc_cabac_tables.svh", "avc_cabac_context_420_table.svh"},
                 "unexpected sealed native dependency")
    top(work / "sony_p_raster_tb.sv")
    driver(work / "sony_p_raster_tb.cpp")
    return [*compiled, CACHE_RTL, WRAPPER]


def verified_reference(args, source):
    proof = json.loads(args.reference_proof.read_text())
    sealed = json.loads(I_PICTURE.read_text())
    expected = sealed["stock_i420_sha256"]
    BASE.require(proof["sealed_native_rtl_receipt_sha256"] == BASE.digest(I_PICTURE) and
                 proof["rtl_sources_sha256"] == sealed["rtl_sources_sha256"] and
                 proof["native_slice_boundaries"] == sealed["native_slice_boundaries"] and
                 any(row in sealed["observations"] for row in proof["observations"]) and
                 BASE.digest(args.reference) == expected == source["reference_au0_i420_sha256"],
                 "expected the exact native AU0 RTL capture")


def timing_records(work, timing, slices, sealed):
    sparse_timing, cache = [], {}
    names = ("bank_reference_beats", "exact_logical_reference_beats", "bank_address_stall_cycles",
             "bank_return_delay_cycles", "generation_installs")
    for line in timing.read_text().splitlines():
        if not line.startswith("VCL_CACHE "):
            sparse_timing.append(line)
            continue
        address, *values = map(int, line.split()[1:])
        BASE.require(address not in cache, "duplicate slice cache observation")
        cache[address] = dict(zip(names, values, strict=True))
        cache[address]["local_reference_beats"] = values[1] - values[0]
    BASE.require(list(cache) == [entry["last_mb"] for entry in slices] and
                 [entry["generation_installs"] for entry in cache.values()] == [1] + [0] * 7,
                 "cache generation or slice coverage changed")
    filtered = work / "residual-timing.log"
    filtered.write_text("\n".join(sparse_timing) + "\n")
    expected = [tuple(row[key] for key in sparse.METRICS) for row in sealed["sparse_residual_activity_by_vcl"]]
    cycles = sparse.timing_records(filtered, slices, expected, sealed["uncoded_luma8_copies_by_vcl"])
    return cycles, list(cache.values())


def replay(args, executable, vectors, intra, stock, slices, sealed):
    observations = []
    scalar = whole.summarize()
    for gap, profile in ((3, "ordered_refills"), (0, "scalar_control")):
        prior = next(row for row in sealed["observations"]
                     if (row["configured_gap_cycles"], row["refill_profile"]) == (gap, profile))
        run = args.work / f"{profile}-gap-{gap}"
        run.mkdir(mode=0o700)
        log, timing, raster = run / "decoder.log", run / "vcl-timing.log", run / "decoded-au3.i420"
        with log.open("x") as output, timing.open("x") as residual:
            completed = subprocess.run([executable, args.reference, vectors, str(gap), raster, profile, *intra],
                                       stdout=output, stderr=residual, timeout=1200)
        if completed.returncode:
            raise ValueError(f"cached native decoder failed\n{timing.read_text()}")
        observed = credits.observations(log, slices, scalar["observations"][int(gap != 0)], profile)
        cycles, cache = timing_records(run, timing, slices, sealed)
        BASE.require(raster.read_bytes() == stock and BASE.digest(raster) == prior["output_i420_sha256"],
                     "cached native raster differs from stock")
        for key in ("native_vcl_start_checkpoints", "native_vcl_terminate_checkpoints"):
            BASE.require(observed[key] == [tuple(row) for row in prior[key]], f"{key} changed")
        for key in ("prediction_samples", "reference_beats", "reference_payload_bytes",
                    "motion_context_commits", "syntax_context_commits"):
            BASE.require(observed["totals"][key] == prior["totals"][key], f"cached reconstruction changed {key}")
        BASE.require(sum(row["exact_logical_reference_beats"] for row in cache) == observed["totals"]["reference_beats"] and
                     all(row["local_reference_beats"] > 0 for row in cache) and sum(cycles) == observed["complete_model_cycles"],
                     "cache replay lost reference or cycle coverage")
        if profile == "ordered_refills":
            BASE.require(all(row["bank_address_stall_cycles"] > 0 and row["bank_return_delay_cycles"] > 0 for row in cache),
                         "ordered replay omitted an independent bank stall")
        observed.update({"gap": gap, "memory_profile": profile, "stock_samples": len(stock),
                         "output_i420_sha256": BASE.digest(raster), "complete_model_cycles_by_vcl": cycles,
                         "active_reference_generation": 42, "reference_cache_by_vcl": cache,
                         "uncached_serial_cycles": prior["complete_model_cycles"]})
        observations.append(observed)
        print(f"{profile}: {len(stock):,} exact samples, {observed['complete_model_cycles']:,} cycles, "
              f"{sum(row['local_reference_beats'] for row in cache):,} local reference beats", flush=True)
        yield observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "reference_proof", "oracle_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--predictor-sources", type=lambda value: Path(value).resolve(), default=credits.native.QPEL)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    sealed = json.loads(SEALED.read_text())
    cache = json.loads((CACHE / "sony-native-p-bank-a-cache-rtl.json").read_text())
    BASE.require(BASE.digest(CACHE_RTL) == cache["sources_sha256"][CACHE_RTL.name],
                 "reference cache differs from the proven leaf")
    verified_reference(args, sealed)
    args.work.mkdir(mode=0o700, parents=True)
    stock, inventory, oracle = sparse.zero.checked_source(args)
    BASE.require(BASE.digest(whole.INVENTORY) == sealed["source_inventory_sha256"] and
                 oracle["augmented_source_sha256"] == sealed["stock_oracle"]["augmented_source_sha256"],
                 "original Sony source or oracle differs")
    first_row = json.loads(RASTER.FIRST_ROW.read_text())
    manifest = json.loads((args.fixture / "packet_manifest.json").read_text())
    vectors, intra = whole.fixtures(args.work, args, manifest, inventory["slices"], stock, first_row)
    BASE.require(BASE.digest(vectors) == sealed["private_vectors_sha256"], "expected exact private native vectors")
    binary = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    predictor = tuple(args.predictor_sources / name for name in credits.native.PREDICTOR)
    executable, compiled = RASTER.build(args.work, binary, first_row["compiled_sources_sha256"], whole.MACROBLOCKS,
                                       extend_sources=lambda work, sources: cached_sources(work, sources, predictor, sealed))
    edits = {"sony_p_raster_tb.sv", "sony_p_raster_tb.cpp"}
    BASE.require({name: value for name, value in compiled.items() if name not in edits | {CACHE_RTL.name, WRAPPER.name}} ==
                 {name: value for name, value in sealed["compiled_sources_sha256"].items() if name not in edits},
                 "cache join modified the native inner decoder")
    receipt = {"schema": "hawkeye-sony-au3-native-p-cached-bank-a-v1", "source_native_access_unit": 3,
               "reference_native_access_unit": 0, "reference_i420_sha256": BASE.digest(args.reference),
               "native_i420_proof_sha256": BASE.digest(args.reference_proof), "uncached_sparse_proof_sha256": BASE.digest(SEALED),
               "private_vectors_sha256": BASE.digest(vectors), "compiled_sources_sha256": compiled,
               "integration_sources_sha256": {path.name: BASE.digest(path) for path in
                                               (Path(__file__), HERE / "stage_cached_picture.py")}}
    destination = args.work / "sony-native-p-cached-picture.json"
    for observations in replay(args, executable, vectors, intra, stock, inventory["slices"], sealed):
        receipt["observations"] = observations
        destination.write_text(json.dumps(receipt, indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
