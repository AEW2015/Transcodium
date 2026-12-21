#!/usr/bin/env python3
"""Verify native Sony AU3 MB2698 luma and chroma residual reconstruction."""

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
RESUME = HERE.parent / "intra_resume"
sys.path.insert(0, str(RESUME))
import test_sony_p_intra_resume as resume
from probe_p_intra_chroma import instrument
from stage_chroma import stage_driver, stage_edge_readback, stage_reconstruction, stage_top

HANDOFF = resume.handoff
RASTER = resume.RASTER
BASE = resume.BASE
FIRST = HANDOFF.TARGET
TARGET = 2698
COUNT = TARGET + 1


def extend_sources(work, sources):
    sources = resume.extend_sources(work, sources)
    stage_top(work / "sony_p_raster_tb.sv")
    stage_edge_readback(work / "avc_uhd_raster_pixel_edges.sv")
    stage_driver(work)
    sources = [stage_reconstruction(path, work) if path.name == "avc_uhd_p_intra8_reconstruct.sv" else path
               for path in sources]
    return sources + sorted(HERE.glob("*.sv"))


def private_target(work, log, surface, rows, headers, prior):
    checkpoints = resume.source_intra_handoff(log, TARGET)
    BASE.require(json.loads(json.dumps(checkpoints)) == prior["next_intra_source_handoff"],
                 "coded intra source checkpoints differ from the sealed boundary")
    stages = checkpoints["source_cabac_checkpoints"]
    transform, *luma, chroma = [
        tuple(map(int, fields.split())) for fields in re.findall(r"HAWKEYE_P_I8_2698 \w+ ([^\n]+)", log.read_text())
    ]
    cbp = stages["cbp"][3]
    BASE.require(len(luma) == 4 and 399 + transform[3] == checkpoints["source_transform_context"] and
                 chroma[:3] == stages["post_intra_modes"] and cbp >> 4 == 2,
                 "expected embedded I_8x8 with coded chroma DC and AC")
    modes = [entry[-1] for entry in luma]
    mode_word = sum(modes[2 * (y//2) + x//2] << (4 * (y*4 + x)) for y in range(4) for x in range(4))
    pixels = RASTER.stock_macroblock(surface, TARGET)
    tiled_luma = b"".join(pixels[16*row + x:16*row + x + 8] for y in (0,8) for x in (0,8) for row in range(y,y+8))
    pixels = tiled_luma + pixels[256:]
    edges = HANDOFF.current_edges(surface, rows, TARGET)
    headers_by_au, _, _, offsets = BASE.trace_sources(headers)
    pps = headers_by_au[3]["pic_parameter_set_id"]
    entries = BASE.expected_from_trace(headers)[pps][2]
    weights = []
    for matrix, size in ((6,64), (1,16), (2,16)):
        raster = sorted((position, weight) for category, _, position, weight in entries if category == matrix)
        BASE.require([position for position, _ in raster] == list(range(size)), "missing source intra scaling list")
        weights.append(bytes(weight for _, weight in raster))
    stock_levels = {(3, *fields[:3]): fields[3] for fields in checkpoints["source_nonzero_levels"]}
    blocks = BASE.block_references(stock_levels, 3, cbp)
    path = work / "private-p-intra-chroma-vectors.txt"
    with path.open("x") as stream:
        print(TARGET, cbp & 15, cbp >> 4, chroma[-2], *stages["qp"][3:], f"{mode_word:x}", file=stream)
        print(*stages["skip"], file=stream)
        for state in (checkpoints["previous_mb_terminate"], stages["type"], transform, chroma,
                      stages["qp"], stages["residual"], stages["terminate"]):
            print(*state[:3], file=stream)
        for block in blocks:
            print(*block, file=stream)
        print(edges.hex(), weights[0].hex(), pixels.hex(), weights[1].hex(), weights[2].hex(), file=stream)
    return path, {
        "address": TARGET, "xy": [TARGET % 240, TARGET // 240], **checkpoints,
        "source_transform_bits_range_offset": transform[:3], "source_luma_modes": modes,
        "source_luma_mode_checkpoints": luma, "source_chroma_mode": chroma[-2],
        "source_chroma_qp_offsets": offsets[pps],
        "source_intra_scaling_lists_sha256": dict(zip(("luma8", "cb4", "cr4"), (sha256(w).hexdigest() for w in weights), strict=True)),
        "causal_input_edges_sha256": sha256(edges).hexdigest(), "reconstructed_pixels_sha256": sha256(pixels).hexdigest(),
    }


def measure(work, executable, args, vectors, first, target, prior):
    observations = []
    for gap, baseline in zip((0,3), prior["observations"], strict=True):
        output = work / f"gaps-{gap}.log"
        with output.open("w") as stream:
            subprocess.run([executable, args.reference, vectors, str(gap), first, target], stdout=stream, check=True, timeout=300)
        lines = output.read_text().splitlines()
        BASE.require(len(lines) == COUNT + 1, "native replay coverage changed")
        metrics = Counter()
        for address, line in enumerate(lines[:TARGET]):
            fields = line.split()
            if address == FIRST:
                BASE.require(fields[:5] == ["INTRA", str(FIRST), "384", "14", "75"], "sealed first intra output changed")
                continue
            au, number, pixels, updates, reads, clamps, tail, _, _, _, _, cycles = map(int, fields)
            BASE.require((au, number, pixels) == (3,address,384), "sealed raster output changed")
            if address > FIRST:
                metrics.update(reference_fetches=reads, clamped_reference_fetches=clamps, motion_context_commits=updates,
                               syntax_context_commits=tail, model_cycles=cycles)
        BASE.require(dict(metrics) == baseline["resumed_p_metrics"], "sealed 2698-macroblock prefix counters changed")
        label, address, pixels, blocks, edges, stalls, cycles = lines[TARGET].split()
        BASE.require((label, int(address), int(pixels), int(blocks), int(edges)) == ("INTRA", TARGET, 384, 14, 75) and
                     lines[-1] == f"INTRA_EDGES {TARGET} 64", "coded intra reconstruction or edge commit incomplete")
        observations.append({"configured_gap_cycles": gap, "macroblocks_matched": COUNT,
                             "target_reconstructed_yuv_samples_matched": int(pixels), "target_residual_slots_matched": int(blocks),
                             "target_causal_input_edges_matched": int(edges), "target_published_edges_matched": 64,
                             "target_reference_reads": 0, "target_pixel_stall_cycles": int(stalls), "target_model_cycles": int(cycles)})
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
    previous_path = RESUME / "sony-p-intra-resume-through-mb2697.json"
    prior = json.loads(previous_path.read_text())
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
        BASE.require(oracle[key] == prior["stock_oracle"][key], f"coded intra oracle changed {key}")
    log = args.oracle_work / "p-raster-probe.log"
    rows = (COUNT + 239) // 240
    stock = RASTER.stock_rows(args.ffmpeg, args.prefix, manifest, rows)
    first, first_target = HANDOFF.private_target(work, log, stock, rows, args.headers)
    first_proof = json.loads((HERE.parent / "intra_handoff" / "sony-p-intra8-handoff.json").read_text())
    BASE.require(json.loads(json.dumps(first_target)) == first_proof["target"], "first embedded intra source checkpoint changed")
    target, checkpoint = private_target(work, log, stock, rows, args.headers, prior)
    cases = RASTER.source_cases(log, stock, FIRST)
    cases.append({"name": "I_8x8", "cbp": first_target["source_cabac_checkpoints"]["cbp"][3], "transform": 1})
    cases.extend(RASTER.source_cases(log, stock, TARGET, start=FIRST + 1))
    cases.append({"name": "I_8x8", "cbp": checkpoint["source_cabac_checkpoints"]["cbp"][3], "transform": 1})
    end_bit = checkpoint["source_cabac_checkpoints"]["terminate"][0]
    vectors, cabac = RASTER.vectors(work, args.fixture, manifest, args.headers, cases, first_row, COUNT,
                                    following_bits=end_bit, separate_addresses=(FIRST,TARGET))
    BASE.require(sha256(cabac[:prior["cabac_window_byte_count"]]).hexdigest() == prior["cabac_window_sha256"],
                 "the original sealed CABAC prefix changed")
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    executable, compiled = RASTER.build(work, verilator, first_row["compiled_sources_sha256"], COUNT, extend_sources=extend_sources)
    observations = measure(work, executable, args, vectors, first, target, prior)
    result = {
        "schema": "hawkeye-sony-native-p-intra-chroma-v1", "result": "PASS", "verified_access_unit": 3,
        "continuous_macroblocks": COUNT, "sealed_prefix_receipt_sha256": BASE.digest(previous_path),
        "stock_oracle": oracle, "cabac_window_byte_count": len(cabac), "cabac_window_sha256": sha256(cabac).hexdigest(),
        "target": checkpoint, "observations": observations,
        "next_unsupported_source_macroblock": resume.source_boundary(log, COUNT, 15),
        "compiled_sources_sha256": compiled,
        "integration_sources_sha256": {name: BASE.digest(HERE / name) for name in
                                       ("test_sony_p_intra_chroma.py", "probe_p_intra_chroma.py", "stage_chroma.py",
                                        "check_coded_intra_edges.inc")},
    }
    output = work / "sony-p-intra-chroma-mb2698.json"
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
