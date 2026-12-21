#!/usr/bin/env python3
"""Capture verified native sparse P reference and reconstruction handshakes."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SPARSE = HERE.parent / "p_native_packed_sparse_residual"
sys.path.insert(0, str(SPARSE))
import replay_native_p_sparse_residual as sparse

BASE, RASTER, whole, credits = sparse.BASE, sparse.RASTER, sparse.whole, sparse.credits


def sources(work, base, predictor):
    return [*sparse.extend_sources(work, base, predictor), HERE / "native_refill_trace.sv"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--sparse-receipt", type=lambda value: Path(value).resolve(),
                        default=SPARSE / "sony-native-p-picture-sparse-residual.json")
    parser.add_argument("--predictor-sources", type=lambda value: Path(value).resolve(), default=credits.native.QPEL)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    baseline = json.loads(args.sparse_receipt.read_text())
    stock, inventory, _ = sparse.zero.checked_source(args)
    first_row = json.loads(RASTER.FIRST_ROW.read_text())
    manifest = json.loads((args.fixture / "packet_manifest.json").read_text())
    vectors, intra = whole.fixtures(args.work, args, manifest, inventory["slices"], stock, first_row)
    BASE.require(BASE.digest(vectors) == baseline["private_vectors_sha256"], "native replay vectors changed")
    binary = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    predictor = tuple(args.predictor_sources / name for name in credits.native.PREDICTOR)
    executable, compiled = RASTER.build(args.work, binary, first_row["compiled_sources_sha256"], whole.MACROBLOCKS,
                                       extend_sources=lambda work, base: sources(work, base, predictor))
    trace_source = compiled.pop("native_refill_trace.sv")
    BASE.require(compiled == baseline["compiled_sources_sha256"], "trace bind changed the verified decoder sources")
    residual = sparse.expected_counts(args.oracle_work / "p-raster-probe.log", inventory["slices"])
    scalar = whole.summarize()
    captures = []
    summary = {"schema": "hawkeye-sony-au3-bank-a-capture-v1", "sparse_receipt_sha256": BASE.digest(args.sparse_receipt),
               "integration_sources_sha256": {Path(__file__).name: BASE.digest(Path(__file__)), "native_refill_trace.sv": trace_source},
               "decoder_compiled_sources_sha256": compiled, "captures": captures}
    for prior in reversed(baseline["observations"]):
        gap, profile = prior["configured_gap_cycles"], prior["refill_profile"]
        run = args.work / f"{profile}-gap-{gap}"
        run.mkdir(mode=0o700)
        log = run / "decoder.log"
        timing = run / "vcl-timing.log"
        surface = run / "decoded-au3.i420"
        with log.open("x") as output, timing.open("x") as recorded:
            completed = subprocess.run([executable, args.reference, vectors, str(gap), surface, profile, *intra],
                                       cwd=run, stdout=output, stderr=recorded, timeout=1500)
        if completed.returncode:
            raise ValueError(f"instrumented native replay failed\n{timing.read_text()}")
        observed = credits.observations(log, inventory["slices"], scalar["observations"][int(gap != 0)], profile)
        cycles = sparse.timing_records(timing, inventory["slices"], residual, baseline["uncoded_luma8_copies_by_vcl"])
        BASE.require(surface.read_bytes() == stock and BASE.digest(surface) == prior["output_i420_sha256"] and
                     observed["totals"] == prior["totals"] and cycles == prior["complete_model_cycles_by_vcl"] and
                     observed["native_vcl_terminate_checkpoints"] == [tuple(item) for item in prior["native_vcl_terminate_checkpoints"]],
                     "trace bind changed native pixels, CABAC boundaries, traffic or timing")
        trace = run / "bank-a-events.txt"
        captures.append({"configured_gap_cycles": gap, "memory_profile": profile, "exact_stock_samples": len(stock),
                         "output_i420_sha256": BASE.digest(surface), "reference_beats": observed["totals"]["reference_beats"],
                         "cycle_counts_by_vcl": cycles, "trace": str(trace.relative_to(args.work)), "trace_sha256": BASE.digest(trace),
                         "trace_bytes": trace.stat().st_size})
        output = args.work / "capture-manifest.json"
        output.write_text(json.dumps(summary, indent=2) + "\n")
        print(f"{profile} gap {gap}: retained {observed['totals']['reference_beats']} reads from verified slice timings", flush=True)


if __name__ == "__main__":
    main()
