#!/usr/bin/env python3
"""Replay the original Sony P slice through its first embedded I_8x8 macroblock."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
RASTER = HERE.parent / "raster"
sys.path.insert(0, str(RASTER))
import test_sony_p_raster as raster
from probe_p_intra8 import instrument
from stage_handoff import stage_driver, stage_entropy, stage_top

BASE = raster.BASE
TARGET = 1023
SOURCE_COUNT = TARGET + 1


def extend_sources(work, sources):
    for name, stage in (("pb_p_raster_replay_top.sv", stage_entropy), ("sony_p_raster_tb.sv", stage_top)):
        stage(work / name)
    stage_driver(work / "sony_p_raster_tb.cpp", HERE / "p_intra_case.inc")
    shutil.copyfile(HERE / "p_intra_predict.inc", work / "p_intra_predict.inc")
    sources.extend(sorted(HERE.glob("*.sv")))
    sources.extend((BASE.SYNTAX / filename for filename in ("avc_cabac_i_pred.sv", "avc_cabac_i_cbp_qp.sv")))
    sources.extend((BASE.AVC / filename for filename in ("avc_uhd_intra8_predict.sv", "avc_uhd_intra8_reconstruct.sv",
                                                        "avc_uhd_chroma_intra_predict.sv")))
    sources.append(BASE.SYNTAX / "intra8_two_edges" / "avc_uhd_intra8_block_edges.sv")
    return sources


def current_edges(surface, rows, address):
    def edges(samples, pitch, size):
        x, y = size * (address % 240), size * (address // 240)
        position = pitch * y + x
        above = samples[position - pitch:position - pitch + size]
        west = bytes(samples[position + pitch * row - 1] for row in range(size))
        right = samples[position - pitch + size:position - pitch + size + 8]
        return above, west, right, samples[position - pitch - 1]

    cb_start, cr_start = 61440 * rows, 76800 * rows
    y, u, v = (edges(surface[start:], pitch, size) for start, pitch, size in
               ((0, 3840, 16), (cb_start, 1920, 8), (cr_start, 1920, 8)))
    return b"".join((*y[:3], *u[:2], *v[:2], bytes((y[3], u[3], v[3]))))


def private_target(work, log, surface, rows, headers):
    stages, levels, _, _, _, _ = raster.SPLIT.read_probe(log)
    previous = stages[3, TARGET - 1, "terminate"][:3]
    stages = {phase: stages[3, TARGET, phase] for phase in ("skip", "type", "cbp", "qp", "residual", "terminate")}
    transform, *prediction_checks, chroma = [
        tuple(map(int, fields.split())) for fields in re.findall(r"HAWKEYE_P_I8 \w+ ([^\n]+)", log.read_text())
    ]
    BASE.require(len(prediction_checks) == 4 and transform[3] == 2 and stages["cbp"][3] >> 4 == 0,
                 "expected the first embedded I_8x8 with two above/left transforms and prediction-only chroma")
    modes = [entry[-1] for entry in prediction_checks]
    mode_word = sum(modes[2 * (y // 2) + x // 2] << (4 * (y * 4 + x)) for y in range(4) for x in range(4))
    cbp = stages["cbp"][3]
    pixels = raster.stock_macroblock(surface, TARGET)
    order = [pixels[16 * row + x:16 * row + x + 8] for y in (0, 8) for x in (0, 8) for row in range(y, y + 8)]
    pixels = b"".join(order) + pixels[256:]
    edges = current_edges(surface, rows, TARGET)
    pps = BASE.trace_sources(headers)[0][3]["pic_parameter_set_id"]
    entries = BASE.expected_from_trace(headers)[pps][2]
    matrix = sorted((position, weight) for category, _, position, weight in entries if category == 6)
    BASE.require([p for p, _ in matrix] == list(range(64)), "missing source Intra8 luma scaling list")
    weights = bytes(weight for _, weight in matrix)
    native_levels = levels[3, TARGET]
    blocks = BASE.block_references(native_levels, 3, cbp)
    path = work / "private-p-intra8-vectors.txt"
    with path.open("x") as stream:
        print(TARGET, cbp & 15, cbp >> 4, chroma[-2], *stages["qp"][3:], f"{mode_word:x}", file=stream)
        print(*stages["skip"], file=stream)
        for state in (previous, stages["type"], transform, chroma, stages["qp"], stages["residual"], stages["terminate"]):
            print(*state[:3], file=stream)
        for block in blocks:
            print(*block, file=stream)
        print(edges.hex(), weights.hex(), pixels.hex(), file=stream)
    return path, {
        "address": TARGET, "xy": [TARGET % 240, TARGET // 240],
        "previous_mb_terminate": previous, "source_cabac_checkpoints": stages,
        "source_transform_context": 399 + transform[3], "source_transform_bits_range_offset": transform[:3],
        "luma_modes": modes, "source_luma_mode_checkpoints": prediction_checks,
        "chroma_mode": chroma[-2], "source_post_modes_bits_range_offset": chroma[:3],
        "source_nonzero_levels": [[key[2] // 4, key[3], value] for key, value in sorted(native_levels.items())],
        "edge_samples_sha256": sha256(edges).hexdigest(), "pixel_sha256": sha256(pixels).hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    oracle = parser.add_mutually_exclusive_group(required=True)
    oracle.add_argument("--oracle-work", type=lambda value: Path(value).resolve())
    oracle.add_argument("--ffmpeg-archive", type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work
    work.mkdir(mode=0o700, parents=True)
    prior_path = RASTER / "sony-p-raster-through-mb1022.json"
    prior = json.loads(prior_path.read_text())
    first_row = json.loads(raster.FIRST_ROW.read_text())
    origin = json.loads(raster.SPLIT.toprow.SEALED.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    BASE.require(BASE.digest(manifest_path) == origin["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == origin["native_reference_i420_sha256"] and
                 BASE.digest(args.prefix) == origin["stock_oracle"]["native_prefix_sha256"], "expected verified original inputs")
    rows = (SOURCE_COUNT + 239) // 240
    if args.oracle_work is None:
        args.oracle_work = work / "oracle"
        args.oracle_work.mkdir()
        raster.probe(args.oracle_work, args.ffmpeg_archive, args.prefix, rows - 1, modify_cabac=instrument)
    oracle = json.loads((args.oracle_work / "oracle-source.json").read_text())
    BASE.require(oracle["ffmpeg_archive_sha256"] == origin["stock_oracle"]["ffmpeg_archive_sha256"] and
                 oracle["native_prefix_sha256"] == BASE.digest(args.prefix), "intra oracle is unpinned")
    log = args.oracle_work / "p-raster-probe.log"
    stock = raster.stock_rows(args.ffmpeg, args.prefix, manifest, rows)
    cases = raster.source_cases(log, stock, TARGET)
    target, checkpoint = private_target(work, log, stock, rows, args.headers)
    vectors, cabac = raster.vectors(work, args.fixture, manifest, args.headers, cases, first_row, TARGET,
                                    following_bits=checkpoint["source_cabac_checkpoints"]["terminate"][0])
    prior_bytes = prior["cabac_window_byte_count"]
    BASE.require(sha256(cabac[:prior_bytes]).hexdigest() == prior["cabac_window_sha256"],
                 "the sealed inter CABAC prefix changed")
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    executable, source_hashes = raster.build(work, verilator, first_row["compiled_sources_sha256"], TARGET,
                                             extend_sources=extend_sources)
    observations = []
    for gap, previous in zip((0, 3), prior["observations"], strict=True):
        run_log = work / f"gaps-{gap}.log"
        with run_log.open("w") as stream:
            subprocess.run([executable, args.reference, vectors, str(gap), target], stdout=stream, check=True, timeout=300)
        lines = run_log.read_text().splitlines()
        count = len(lines) - 1
        BASE.require(count == TARGET, "sealed prefix coverage changed")
        actual = [tuple(map(int, line.split())) for line in lines[:-1]]
        BASE.require(all(row[:3] == (3, index, 384) for index, row in enumerate(actual)), "sealed prefix pixels changed")
        for column, key in ((4, "reference_fetches"), (5, "clamped_reference_fetches"), (6, "header_and_residual_context_commits")):
            BASE.require(sum(row[column] for row in actual) == previous["first_row"][key] + previous["additional_row"][key],
                         f"sealed prefix {key} changed")
        label, *result = lines[-1].split()
        address, pixels, blocks, edges, pixel_stalls, cycles = map(int, result)
        BASE.require(label == "INTRA" and (address, pixels, blocks, edges) == (TARGET, 384, 14, 75), "incomplete native intra handoff")
        observations.append({"configured_gap_cycles": gap, "prefix_macroblocks_verified": count,
                             "target_reconstruction_samples_matched": pixels, "target_residual_blocks_matched": blocks,
                             "target_causal_edge_samples_matched": edges, "target_reference_fetches": 0,
                             "target_pixel_stall_cycles": pixel_stalls, "target_model_cycles": cycles})
    output = {
        "schema": "hawkeye-sony-native-p-intra8-v1", "result": "PASS",
        "scope": "one continuous native AU3 slice through the first embedded I_8x8 macroblock",
        "verified_access_unit": 3, "continuous_macroblocks": SOURCE_COUNT,
        "prior_receipt_sha256": BASE.digest(prior_path), "stock_oracle": oracle,
        "cabac_window_sha256": sha256(cabac).hexdigest(), "cabac_window_byte_count": len(cabac),
        "target": checkpoint, "observations": observations, "rtl_sources_sha256": source_hashes,
        "integration_sources_sha256": {name: BASE.digest(HERE / name) for name in
                                       ("probe_p_intra8.py", "stage_handoff.py", "p_intra_case.inc", "p_intra_predict.inc")},
    }
    result = work / "sony-p-intra8-handoff.json"
    result.write_text(json.dumps(output, indent=2) + "\n")
    print(result)


if __name__ == "__main__":
    main()
