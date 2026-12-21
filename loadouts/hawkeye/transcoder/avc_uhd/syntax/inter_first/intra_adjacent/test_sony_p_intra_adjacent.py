#!/usr/bin/env python3
"""Replay Sony AU3 through its adjacent I_8x8 blocks and following P region."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
CHROMA = HERE.parent / "intra_chroma"
sys.path.insert(0, str(CHROMA))
import test_sony_p_intra_chroma as chroma
from probe_p_intra_adjacent import instrument
from stage_adjacent import stage_driver, stage_entropy, stage_intra_worker, stage_top

RESUME, HANDOFF, RASTER, BASE = chroma.RESUME, chroma.HANDOFF, chroma.RASTER, chroma.BASE
FIRST, CODED, TARGET, COUNT = chroma.FIRST, chroma.TARGET, 2699, 2883


def extend_sources(work, sources):
    sources = chroma.extend_sources(work, sources)
    stage_entropy(work / "pb_p_raster_replay_top.sv")
    stage_top(work / "sony_p_raster_tb.sv")
    stage_driver(work)
    sources = [stage_intra_worker(path, work) if path.name == "avc_cabac_p_intra8_handoff.sv" else path for path in sources]
    return sources + sorted(HERE.glob("*.sv"))


def adjacent_target(work, log, stock, rows, prior_vector):
    reference = chroma.resume.source_intra_handoff(log, TARGET)
    stages = reference["source_cabac_checkpoints"]
    transform, *luma, chroma_mode = [
        tuple(map(int, fields.split())) for fields in re.findall(r"HAWKEYE_P_I8_2699 \w+ ([^\n]+)", log.read_text())
    ]
    pattern = stages["cbp"][3]
    BASE.require(len(luma) == 4 and 399 + transform[3] == reference["source_transform_context"] and
                 chroma_mode[:3] == stages["post_intra_modes"] and pattern == 31,
                 "expected the adjacent source I_8x8 with coded Cr DC")
    modes = [item[-1] for item in luma]
    mode_word = sum(modes[2*(y//2) + x//2] << (4*(y*4 + x)) for y in range(4) for x in range(4))
    pixels = RASTER.stock_macroblock(stock, TARGET)
    luma_tiles = b"".join(pixels[16*row+x:16*row+x+8] for y in (0, 8) for x in (0, 8) for row in range(y, y+8))
    pixels = luma_tiles + pixels[256:]
    edges = HANDOFF.current_edges(stock, rows, TARGET)
    _, luma_weights, _, cb_weights, cr_weights = prior_vector.read_text().splitlines()[-1].split()
    levels = {(3, *record[:3]): record[3] for record in reference["source_nonzero_levels"]}
    blocks = BASE.block_references(levels, 3, pattern)
    path = work / "private-p-intra-adjacent-vectors.txt"
    with path.open("x") as stream:
        print(TARGET, pattern & 15, pattern >> 4, chroma_mode[-2], *stages["qp"][3:], f"{mode_word:x}", file=stream)
        print(*stages["skip"], file=stream)
        for state in (reference["previous_mb_terminate"], stages["type"], transform, chroma_mode, stages["qp"],
                      stages["residual"], stages["terminate"]):
            print(*state[:3], file=stream)
        for block in blocks:
            print(*block, file=stream)
        print(edges.hex(), luma_weights, pixels.hex(), cb_weights, cr_weights, file=stream)
    return path, {"address": TARGET, "xy": [TARGET % 240, TARGET // 240], **reference, "source_luma_modes": modes,
                  "source_luma_mode_checkpoints": luma, "source_chroma_mode": chroma_mode[-2],
                  "source_transform_bits_range_offset": transform[:3],
                  "causal_input_edges_sha256": sha256(edges).hexdigest(), "reconstructed_pixels_sha256": sha256(pixels).hexdigest()}


def measure(work, executable, args, vectors, first, coded, adjacent, prefix, coded_proof, cases):
    results = []
    for gap, prefix_schedule, coded_schedule in zip((0, 3), prefix["observations"], coded_proof["observations"], strict=True):
        path = work / f"gaps-{gap}.log"
        with path.open("w") as output:
            subprocess.run([executable, args.reference, vectors, str(gap), first, coded, adjacent],
                           stdout=output, check=True, timeout=300)
        prefix_metrics, added_metrics, added_shapes = Counter(), Counter(), Counter()
        reconstructed = 0
        intra, readback = {}, {}
        for line in path.read_text().splitlines():
            fields = line.split()
            if fields[0] == "INTRA_EDGES":
                address, published = map(int, fields[1:])
                BASE.require(address == reconstructed - 1 and published == 64, "unexpected committed-edge readback")
                readback[address] = published
                continue
            if fields[0] == "INTRA":
                address, pixels, blocks, edges, stalls, cycles = map(int, fields[1:])
                BASE.require(address == reconstructed and address in (FIRST, CODED, TARGET) and
                             (pixels, blocks, edges) == (384, 14, 75), "embedded intra reconstruction differs")
                intra[address] = (stalls, cycles)
            else:
                au, address, pixels, updates, reads, clamps, commits, _, _, _, _, cycles = map(int, fields)
                BASE.require((au, address, pixels, updates) == (3, reconstructed, 384, len(cases[address]["updates"])),
                             "native inter replay skipped a macroblock or changed its motion syntax")
                metrics = {"reference_fetches": reads, "clamped_reference_fetches": clamps, "motion_context_commits": updates,
                           "syntax_context_commits": commits, "model_cycles": cycles}
                if FIRST < address < CODED:
                    prefix_metrics.update(metrics)
                if address > TARGET:
                    added_metrics.update(metrics)
                    added_shapes[cases[address]["name"]] += 1
            reconstructed += 1
        BASE.require(reconstructed == COUNT and len(intra) == 3 and readback == {CODED:64, TARGET:64},
                     "the adjacent intra and resumed P window did not complete")
        BASE.require(dict(prefix_metrics) == prefix_schedule["resumed_p_metrics"] and
                     intra[CODED] == (coded_schedule["target_pixel_stall_cycles"], coded_schedule["target_model_cycles"]),
                     "the sealed inter counters or coded intra latency changed")
        stalls, cycles = intra[TARGET]
        results.append({"configured_gap_cycles": gap, "continuous_macroblocks": COUNT,
                        "target_reconstruction_bytes_matched": 384, "target_residual_slots_matched": 14,
                        "target_causal_input_edges_matched": 75, "target_same_row_neighbor_bytes_from_mb2698": 32,
                        "target_published_edges_matched": readback[TARGET],
                        "target_output_edge_bytes_used_by_mb2700": 32, "target_reference_reads": 0,
                        "target_pixel_stall_cycles": stalls, "target_model_cycles": cycles,
                        "resumed_macroblocks": COUNT - TARGET - 1,
                        "resumed_prediction_samples_matched": (COUNT - TARGET - 1) * 384,
                        "resumed_final_samples_matched": (COUNT - TARGET - 1) * 384,
                        "resumed_source_types": dict(sorted(added_shapes.items())), "resumed_metrics": dict(added_metrics)})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    option = parser.add_mutually_exclusive_group(required=True)
    option.add_argument("--oracle-work", type=lambda value: Path(value).resolve())
    option.add_argument("--ffmpeg-archive", type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work
    work.mkdir(mode=0o700, parents=True)
    prefix_path = RESUME / "sony-p-intra-resume-through-mb2697.json"
    coded_path = CHROMA / "sony-p-intra-chroma-mb2698.json"
    prefix, coded = (json.loads(path.read_text()) for path in (prefix_path, coded_path))
    first_row = json.loads(RASTER.FIRST_ROW.read_text())
    origin = json.loads(RASTER.SPLIT.toprow.SEALED.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    BASE.require(BASE.digest(manifest_path) == origin["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == origin["native_reference_i420_sha256"] and
                 BASE.digest(args.prefix) == origin["stock_oracle"]["native_prefix_sha256"], "expected verified original inputs")
    if args.oracle_work is None:
        args.oracle_work = work / "oracle"
        args.oracle_work.mkdir()
        RASTER.probe(args.oracle_work, args.ffmpeg_archive, args.prefix, 15, modify_cabac=instrument)
    oracle = json.loads((args.oracle_work / "oracle-source.json").read_text())
    for key in ("ffmpeg_archive_sha256", "native_prefix_sha256"):
        BASE.require(oracle[key] == coded["stock_oracle"][key], f"adjacent intra oracle changed {key}")
    rows = (COUNT + 239) // 240
    log = args.oracle_work / "p-raster-probe.log"
    stock = RASTER.stock_rows(args.ffmpeg, args.prefix, manifest, rows)
    first_vector, first_target = HANDOFF.private_target(work, log, stock, rows, args.headers)
    coded_vector, coded_target = chroma.private_target(work, log, stock, rows, args.headers, prefix)
    BASE.require(json.loads(json.dumps(coded_target)) == coded["target"], "sealed coded intra source changed")
    target_vector, target = adjacent_target(work, log, stock, rows, coded_vector)
    cases = RASTER.source_cases(log, stock, FIRST)
    cases.append({"name": "I_8x8", "cbp": first_target["source_cabac_checkpoints"]["cbp"][3], "transform": 1})
    cases.extend(RASTER.source_cases(log, stock, CODED, start=FIRST + 1))
    for checkpoint in (coded_target, target):
        cases.append({"name": "I_8x8", "cbp": checkpoint["source_cabac_checkpoints"]["cbp"][3], "transform": 1})
    cases.extend(RASTER.source_cases(log, stock, COUNT, start=TARGET + 1))
    vectors, cabac = RASTER.vectors(work, args.fixture, manifest, args.headers, cases, first_row, COUNT,
                                    separate_addresses=(FIRST, CODED, TARGET))
    BASE.require(sha256(cabac[:coded["cabac_window_byte_count"]]).hexdigest() == coded["cabac_window_sha256"],
                 "the original sealed CABAC prefix changed")
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    executable, compiled = RASTER.build(work, verilator, first_row["compiled_sources_sha256"], COUNT, extend_sources=extend_sources)
    results = measure(work, executable, args, vectors, first_vector, coded_vector, target_vector, prefix, coded, cases)
    first_p = cases[TARGET + 1]
    receipt = {
        "schema": "hawkeye-sony-native-p-intra-adjacent-v1", "result": "PASS",
        "verified_access_unit": 3, "continuous_macroblocks": COUNT,
        "sealed_prefix_receipt_sha256": BASE.digest(coded_path), "stock_oracle": oracle,
        "cabac_window_byte_count": len(cabac), "cabac_window_sha256": sha256(cabac).hexdigest(),
        "target": {**target, "rtl_chroma_context": 65, "rtl_left_luma_modes": [2,2,2,2], "rtl_left_chroma_mode_nonzero": True},
        "first_resumed_p": {"address": TARGET + 1, "type": first_p["name"], "effective_motion": first_p["motion"][0],
                            "stock_cabac_checkpoints": first_p["boundaries"]},
        "following_source_operation": chroma.resume.source_boundary(log, COUNT, 15),
        "observations": results, "compiled_sources_sha256": compiled,
        "integration_sources_sha256": {name: BASE.digest(HERE / name) for name in
                                       ("test_sony_p_intra_adjacent.py", "probe_p_intra_adjacent.py", "stage_adjacent.py")},
    }
    output = work / "sony-p-intra-adjacent-mb2699.json"
    output.write_text(json.dumps(receipt, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
