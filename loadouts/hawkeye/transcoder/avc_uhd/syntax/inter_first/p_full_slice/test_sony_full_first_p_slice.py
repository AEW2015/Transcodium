#!/usr/bin/env python3
"""Decode the first native Sony AU3 P slice through its positive CABAC terminator."""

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
ADJACENT = HERE.parent / "intra_adjacent"
sys.path.insert(0, str(ADJACENT))
import test_sony_p_intra_adjacent as adjacent
from probe_p_full_slice import instrument
from stage_full_slice import stage_driver

CHROMA, RESUME, HANDOFF, RASTER, BASE = adjacent.CHROMA, adjacent.RESUME, adjacent.HANDOFF, adjacent.RASTER, adjacent.BASE
FIRST, CODED, ADJOINING, LAST_INTRA, LAST_MB = adjacent.FIRST, adjacent.CODED, adjacent.TARGET, 2883, 3839
INTRA_ADDRESSES = (FIRST, CODED, ADJOINING, LAST_INTRA)


def extend_sources(work, sources):
    sources = adjacent.extend_sources(work, sources)
    stage_driver(work)
    return sources


def final_intra_target(work, log, stock, rows, prior_vector):
    stages, coefficients, _, _, _, _ = RASTER.SPLIT.read_probe(log)
    address = LAST_INTRA
    previous = stages[3, address - 1, "terminate"][:3]
    checkpoints = {phase: stages[3, address, phase] for phase in ("skip", "type", "cbp", "qp", "residual", "terminate")}
    transform, *luma, chroma = [
        tuple(map(int, fields.split())) for fields in re.findall(r"HAWKEYE_P_I8_2883 \w+ ([^\n]+)", log.read_text())
    ]
    BASE.require(len(luma) == 4 and checkpoints["cbp"][3] == 31, "expected the last original intra with coded chroma DC")
    modes = [entry[-1] for entry in luma]
    mode_word = sum(modes[2*(y//2) + x//2] << (4*(y*4 + x)) for y in range(4) for x in range(4))
    pixels = RASTER.stock_macroblock(stock, address)
    tiled = b"".join(pixels[16*row+x:16*row+x+8] for y in (0, 8) for x in (0, 8) for row in range(y, y+8))
    pixels = tiled + pixels[256:]
    edges = HANDOFF.current_edges(stock, rows, address)
    _, luma_weights, _, cb_weights, cr_weights = prior_vector.read_text().splitlines()[-1].split()
    levels = coefficients[3, address]
    cbp = checkpoints["cbp"][3]
    path = work / "private-p-last-intra-vectors.txt"
    with path.open("x") as stream:
        print(address, cbp & 15, cbp >> 4, chroma[-2], *checkpoints["qp"][3:], f"{mode_word:x}", file=stream)
        print(*checkpoints["skip"], file=stream)
        for state in (previous, checkpoints["type"], transform, chroma, checkpoints["qp"],
                      checkpoints["residual"], checkpoints["terminate"]):
            print(*state[:3], file=stream)
        for block in BASE.block_references(levels, 3, cbp):
            print(*block, file=stream)
        print(edges.hex(), luma_weights, pixels.hex(), cb_weights, cr_weights, file=stream)
    return path, {"address": address, "xy": [address % 240, address // 240], "previous_mb_terminate": previous,
                  "source_cabac_checkpoints": checkpoints, "source_transform_context": 399 + transform[3],
                  "source_transform_bits_range_offset": transform[:3], "source_luma_modes": modes,
                  "source_luma_mode_checkpoints": luma, "source_chroma_mode": chroma[-2],
                  "source_post_modes_bits_range_offset": chroma[:3],
                  "source_nonzero_levels": [[*key[1:], value] for key, value in sorted(levels.items())],
                  "causal_input_edges_sha256": sha256(edges).hexdigest(), "reconstructed_pixels_sha256": sha256(pixels).hexdigest()}


def measure(work, executable, reference, vectors, targets, cases, native, prefix, adjacent_proof):
    observations = []
    schedules = zip((0, 3), prefix["observations"], adjacent_proof["observations"], strict=True)
    for gap, prefix_schedule, adjacent_schedule in schedules:
        path = work / f"gaps-{gap}.log"
        with path.open("w") as stream:
            subprocess.run([executable, reference, vectors, str(gap), *targets],
                           stdout=stream, check=True, timeout=480)
        prefix_metrics, adjacent_metrics, final_metrics, total_metrics = Counter(), Counter(), Counter(), Counter()
        reconstructed = 0
        intra, readbacks, terminal = {}, {}, None
        for line in path.read_text().splitlines():
            tag, *fields = line.split()
            if tag == "INTRA_EDGES":
                address, samples = map(int, fields)
                BASE.require(address == reconstructed - 1 and samples == 64, "native intra line-store readback differs")
                readbacks[address] = samples
                continue
            if tag == "NATIVE_TERMINATE":
                terminal = tuple(map(int, fields))
                continue
            if tag == "INTRA":
                address, pixels, blocks, edges, stalls, cycles = map(int, fields)
                BASE.require(address in INTRA_ADDRESSES and (pixels, blocks, edges) == (384, 14, 75),
                             "unexpected embedded intra reconstruction")
                intra[address] = (stalls, cycles)
            else:
                au = int(tag)
                address, pixels, updates, reads, clamps, commits, _, _, _, _, cycles = map(int, fields)
                BASE.require((au, pixels, updates) == (3, 384, len(cases[address]["updates"])),
                             "native inter output coverage differs")
                metrics = {"reference_fetches": reads, "clamped_reference_fetches": clamps, "motion_context_commits": updates,
                           "syntax_context_commits": commits, "model_cycles": cycles}
                total_metrics.update(metrics)
                if FIRST < address < CODED:
                    prefix_metrics.update(metrics)
                elif ADJOINING < address < LAST_INTRA:
                    adjacent_metrics.update(metrics)
                elif address > LAST_INTRA:
                    final_metrics.update(metrics)
            BASE.require(address == reconstructed, "native raster omitted or repeated a macroblock")
            reconstructed += 1
        expected_terminal = (*cases[LAST_MB]["boundaries"]["terminate"][:4], len(native), 224)
        BASE.require(terminal == expected_terminal and reconstructed == LAST_MB + 1 and
                     tuple(intra) == INTRA_ADDRESSES and readbacks == {CODED:64, ADJOINING:64, LAST_INTRA:64},
                     "final positive terminator, full native drain, intra lanes, or raster coverage differs")
        BASE.require(dict(prefix_metrics) == prefix_schedule["resumed_p_metrics"] and
                     dict(adjacent_metrics) == adjacent_schedule["resumed_metrics"] and
                     intra[ADJOINING] == (adjacent_schedule["target_pixel_stall_cycles"], adjacent_schedule["target_model_cycles"]),
                     "sealed source-window counters changed")
        intra_cycles = sum(value[1] for value in intra.values())
        last_stalls, last_intra_cycles = intra[LAST_INTRA]
        observations.append({"configured_gap_cycles": gap, "native_macroblocks_verified": reconstructed,
                             "native_reconstruction_samples_matched": 384 * reconstructed,
                             "embedded_intra_count": len(intra), "published_edge_readbacks_at_p_entries": terminal[5],
                             "last_intra_reconstruction_samples_matched": 384, "last_intra_causal_samples_matched": 75,
                             "last_intra_published_edges_matched": readbacks[LAST_INTRA],
                             "last_intra_pixel_stall_cycles": last_stalls, "last_intra_model_cycles": last_intra_cycles,
                             "final_resumed_p_macroblocks": LAST_MB - LAST_INTRA,
                             "final_resumed_p_metrics": dict(final_metrics),
                             "positive_terminate_arithmetic_and_bin": terminal[:4],
                             "cabac_payload_bytes_accepted": terminal[4], "total_p_metrics": dict(total_metrics),
                             "total_embedded_intra_model_cycles": intra_cycles})
    return observations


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
    adjacent_path = ADJACENT / "sony-p-intra-adjacent-mb2699.json"
    prefix, coded, adjacent_proof = (json.loads(path.read_text()) for path in (prefix_path, coded_path, adjacent_path))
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
        BASE.require(oracle[key] == adjacent_proof["stock_oracle"][key], f"complete-slice oracle changed {key}")
    rows = (LAST_MB + 1)//240
    log = args.oracle_work / "p-raster-probe.log"
    stock = RASTER.stock_rows(args.ffmpeg, args.prefix, manifest, rows)
    first_vector, first_target = HANDOFF.private_target(work, log, stock, rows, args.headers)
    coded_vector, coded_target = adjacent.chroma.private_target(work, log, stock, rows, args.headers, prefix)
    adjacent_vector, adjacent_target = adjacent.adjacent_target(work, log, stock, rows, coded_vector)
    last_vector, last_target = final_intra_target(work, log, stock, rows, coded_vector)
    BASE.require(json.loads(json.dumps(coded_target)) == coded["target"] and all(
        adjacent_proof["target"][key] == value for key, value in json.loads(json.dumps(adjacent_target)).items()),
        "sealed adjacent intra source checkpoints changed")
    cases = RASTER.source_cases(log, stock, FIRST)
    cases.append({"name": "I_8x8", "cbp": first_target["source_cabac_checkpoints"]["cbp"][3], "transform": 1})
    cases.extend(RASTER.source_cases(log, stock, CODED, start=FIRST + 1))
    for checkpoint in (coded_target, adjacent_target):
        cases.append({"name": "I_8x8", "cbp": checkpoint["source_cabac_checkpoints"]["cbp"][3], "transform": 1})
    cases.extend(RASTER.source_cases(log, stock, LAST_INTRA, start=ADJOINING + 1))
    cases.append({"name": "I_8x8", "cbp": last_target["source_cabac_checkpoints"]["cbp"][3], "transform": 1})
    cases.extend(RASTER.source_cases(log, stock, LAST_MB + 1, start=LAST_INTRA + 1, terminating_address=LAST_MB))
    vectors, cabac = RASTER.vectors(work, args.fixture, manifest, args.headers, cases, first_row,
                                    LAST_MB + 1, separate_addresses=INTRA_ADDRESSES)
    BASE.require(sha256(cabac[:adjacent_proof["cabac_window_byte_count"]]).hexdigest() == adjacent_proof["cabac_window_sha256"],
                 "the original sealed CABAC prefix changed")
    rbsp = BASE.row.original_nal(args.fixture, manifest, {"au": 3, "first_mb": 0})
    cabac_start = len(rbsp) - len(cabac)
    BASE.require(cabac_start == 5 and rbsp[cabac_start:] == cabac and cases[LAST_MB]["boundaries"]["terminate"][3] == 1,
                 "expected the original first VCL RBSP to its positive terminator")
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    executable, compiled = RASTER.build(work, verilator, first_row["compiled_sources_sha256"], LAST_MB + 1, extend_sources=extend_sources)
    vectors_intra = (first_vector, coded_vector, adjacent_vector, last_vector)
    results = measure(work, executable, args.reference, vectors, vectors_intra, cases, cabac, prefix, adjacent_proof)
    receipt = {
        "schema": "hawkeye-sony-native-full-first-p-slice-v1", "result": "PASS", "verified_access_unit": 3,
        "first_macroblock": 0, "last_macroblock": LAST_MB, "native_macroblocks_verified": LAST_MB + 1,
        "first_slice_raster_rows": rows, "full_native_rbsp_bytes": len(rbsp),
        "full_native_rbsp_sha256": sha256(rbsp).hexdigest(), "cabac_start_offset_bytes": cabac_start,
        "cabac_payload_bytes": len(cabac), "cabac_payload_sha256": sha256(cabac).hexdigest(),
        "sealed_adjacent_receipt_sha256": BASE.digest(adjacent_path), "stock_oracle": oracle,
        "last_intra": last_target, "last_macroblock_stock_cabac": cases[LAST_MB]["boundaries"],
        "source_types": dict(sorted(Counter(case["name"] for case in cases).items())),
        "observations": results, "compiled_sources_sha256": compiled,
        "integration_sources_sha256": {name: BASE.digest(HERE / name) for name in
                                       ("test_sony_full_first_p_slice.py", "probe_p_full_slice.py", "stage_full_slice.py")},
    }
    output = work / "sony-full-first-p-slice.json"
    output.write_text(json.dumps(receipt, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
