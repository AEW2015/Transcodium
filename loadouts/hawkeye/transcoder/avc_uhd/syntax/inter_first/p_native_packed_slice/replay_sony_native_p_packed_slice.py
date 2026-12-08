#!/usr/bin/env python3
"""Decode original Sony P VCL0 through live CABAC and the packed inter path."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
QPEL = HERE.parent / "qpel"
SAME = HERE.parent / "p_same_instance_picture"
RECONSTRUCT = HERE.parent / "p_packed_reconstruct"
CONTROL = HERE.parent / "p_full_slice" / "sony-full-first-p-slice.json"
sys.path[:0] = [str(SAME), str(RECONSTRUCT)]
import test_sony_p_same_instance as whole
from replay_sony_p_packed_reconstruct import PREDICTOR, stage_worker
from stage_native_packed_slice import stage_driver, stage_top

BASE, RASTER = whole.BASE, whole.RASTER


def extend_sources(work, sources, rows, predictor):
    sources = whole.extend_sources(work, sources)
    packed_worker = stage_worker(work)
    stage_top(work / "sony_p_raster_tb.sv")
    stage_driver(work, rows)
    replaced = {"avc_uhd_inter_transform8_reconstruct.sv", "avc_uhd_inter_p_grid_predict.sv", "avc_uhd_inter_p_row_predict.sv"}
    return [path for path in sources if path.name not in replaced] + [packed_worker, *predictor]


def verified_run(log, original, control):
    next_address = 0
    starts, ends = [], []
    intra, committed = {}, {}
    metrics = Counter()
    with log.open() as stream:
        for line in stream:
            tag, *fields = line.split()
            values = tuple(map(int, fields))
            if tag == "NATIVE_RESTART":
                starts.append(values)
                continue
            if tag == "NATIVE_TERMINATE":
                ends.append(values)
                continue
            if tag == "INTRA_EDGES":
                address, samples = values
                BASE.require(samples == 64 and address == next_address - 1, "embedded intra edge publication differs")
                committed[address] = samples
                continue
            if tag == "INTRA":
                address, pixels, blocks, edges, stalls, cycles = values
                BASE.require((blocks, edges) == (14, 75), "embedded intra residual or causal edges differ")
                intra[address] = {"model_cycles": cycles, "pixel_stall_cycles": stalls}
            else:
                address, pixels, updates, beats, payload, tail, _, _, _, _, cycles = values
                BASE.require(int(tag) == 3 and payload == 32 * beats, "unexpected packed fetch path")
                metrics.update(reference_beats=beats, reference_payload_bytes=payload, predicted_samples=pixels,
                               motion_context_commits=updates, syntax_context_commits=tail, inter_model_cycles=cycles)
            BASE.require(address == next_address and pixels == 384, f"missing native MB{next_address}")
            next_address += 1
    expected_start = (0, 0, 0, 0, 0, 9, 510, original["initial_cabac_offset"])
    expected_end = (*control["positive_terminate_arithmetic_and_bin"], control["cabac_payload_bytes_accepted"],
                    control["published_edge_readbacks_at_p_entries"])
    embedded = [entry["address"] for entry in original["intra_macroblocks"]]
    BASE.require(starts == [expected_start] and ends == [expected_end], "native slice start, genuine positive terminator or drain differs")
    BASE.require(next_address == original["macroblocks"] and list(intra) == embedded and
                 committed == {address: 64 for address in embedded[1:]}, "native full slice raster or intra publication differs")
    for key in ("motion_context_commits", "syntax_context_commits"):
        BASE.require(metrics[key] == control["total_p_metrics"][key], f"native CABAC {key} changed")
    return {"native_macroblocks": next_address, "native_cabac_start": starts[0], "native_positive_terminate": ends[0],
            "embedded_intra": intra, "published_intra_edges": committed,
            "packed": dict(metrics), "scalar_control": control["total_p_metrics"]}


def planar_slice(stock, rows):
    start = 0
    visible = bytearray()
    for width, height, slice_height in ((3840, 2160, 16 * rows), (1920, 1080, 8 * rows), (1920, 1080, 8 * rows)):
        visible.extend(stock[start:start + width * slice_height])
        start += width * height
    return bytes(visible)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--predictor-sources", type=lambda value: Path(value).resolve(), default=QPEL)
    parser.add_argument("--predictor-receipt", type=lambda value: Path(value).resolve(),
                        default=QPEL / "qpel-p-reference-beats-replay.json")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work
    work.mkdir(mode=0o700, parents=True)
    inventory = json.loads(whole.INVENTORY.read_text())
    original = inventory["slices"][0]
    rows = original["rows"]
    control = json.loads(CONTROL.read_text())
    BASE.require(original["cabac_payload_sha256"] == control["cabac_payload_sha256"] and
                 original["last_mb"] == control["last_macroblock"], "sealed native VCL0 source differs")
    origin = json.loads(RASTER.SPLIT.toprow.SEALED.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    BASE.require(BASE.digest(manifest_path) == origin["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == origin["native_reference_i420_sha256"] and
                 BASE.digest(args.prefix) == inventory["stock_oracle"]["native_prefix_sha256"], "expected verified native inputs")
    oracle = json.loads((args.oracle_work / "oracle-source.json").read_text())
    for key in ("ffmpeg_archive_sha256", "native_prefix_sha256"):
        BASE.require(oracle[key] == inventory["stock_oracle"][key], f"stock oracle changed {key}")

    stock = RASTER.stock_rows(args.ffmpeg, args.prefix, manifest, whole.ROWS)
    expected = planar_slice(stock, rows)
    first_row = json.loads(RASTER.FIRST_ROW.read_text())
    vectors, intra = whole.fixtures(work, args, manifest, [original], stock, first_row)
    del stock
    predictor = tuple(args.predictor_sources / name for name in PREDICTOR)
    predictor_control = json.loads(args.predictor_receipt.read_text())
    predictor_matches = all(BASE.digest(path) == predictor_control["source_sha256"][path.name] for path in predictor)
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    executable, compiled_sources = RASTER.build(
        work, verilator, first_row["compiled_sources_sha256"], original["macroblocks"],
        extend_sources=lambda scratch, sources: extend_sources(scratch, sources, rows, predictor))

    observations = []
    for reference in control["observations"]:
        gap = reference["configured_gap_cycles"]
        log = work / f"packed-gaps-{gap}.log"
        raster = work / f"sony-au3-vcl0-packed-gap-{gap}.i420"
        with log.open("x") as stream:
            subprocess.run([executable, args.reference, vectors, str(gap), raster, *intra], stdout=stream, check=True, timeout=900)
        result = verified_run(log, original, reference)
        BASE.require(raster.read_bytes() == expected, "assembled native VCL0 output differs from stock decode")
        result.update(configured_gap_cycles=gap, reconstructed_samples_matched=len(expected), output_i420_sha256=BASE.digest(raster))
        observations.append(result)
        print(f"Gap {gap} decoded {result['native_macroblocks']} native blocks and matched {len(expected)} bytes", flush=True)
    BASE.require(observations[0]["output_i420_sha256"] == observations[1]["output_i420_sha256"], "packed stalled raster changed")
    receipt = {
        "schema": "hawkeye-sony-native-p-vcl0-packed-reconstruction-v1", "result": "PASS", "source_access_unit": 3,
        "source_slice_index": 0, "output_width": 3840, "output_height": rows * 16,
        "source_inventory_sha256": BASE.digest(whole.INVENTORY), "source_native_cabac_payload_sha256": original["cabac_payload_sha256"],
        "scalar_native_control_sha256": BASE.digest(CONTROL), "packed_predictor_control_sha256": BASE.digest(args.predictor_receipt),
        "packed_predictor_sources_match_control": predictor_matches, "stock_oracle": oracle,
        "stock_slice_i420_sha256": sha256(expected).hexdigest(), "native_reference_au0_i420_sha256": BASE.digest(args.reference),
        "private_vectors_sha256": BASE.digest(vectors), "observations": observations, "compiled_sources_sha256": compiled_sources,
        "integration_sources_sha256": {name: BASE.digest(HERE / name) for name in
                                        (Path(__file__).name, "stage_native_packed_slice.py")},
    }
    output = work / "sony-native-p-vcl0-packed-reconstruction.json"
    output.write_text(json.dumps(receipt, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
