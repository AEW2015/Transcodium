#!/usr/bin/env python3
"""Verify native Sony P CABAC restarts and a complete second VCL slice."""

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
FULL = HERE.parent / "p_full_slice"
sys.path.insert(0, str(FULL))
import test_sony_full_first_p_slice as full
from picture_inventory import inventory, picture_headers
from probe_p_picture import probe
from stage_slice_restart import stage_driver, stage_entropy, stage_local_modes, stage_motion_history, stage_pixels, stage_syntax_history, stage_top

BASE, RASTER, CHROMA, HANDOFF, ADJACENT = full.BASE, full.RASTER, full.CHROMA, full.HANDOFF, full.ADJACENT
RESUME = full.RESUME
adjacent = full.adjacent
FULL_ENDS = (3839, 7919)
SECOND_INTRA = (4383, 6496, 7449)
INTRA_ADDRESSES = (*full.INTRA_ADDRESSES, *SECOND_INTRA)
COUNT = 8674


def extend_sources(work, sources):
    sources = full.extend_sources(work, sources)
    stage_entropy(work / "pb_p_raster_replay_top.sv")
    stage_top(work / "sony_p_raster_tb.sv")
    stage_motion_history(work / "avc_cabac_p_raster_motion.sv")
    stage_pixels(work / "avc_uhd_raster_pixel_edges.sv")
    stage_driver(work)
    new_sources = []
    for path in sources:
        if path.name == "avc_uhd_p_raster_syntax_state.sv":
            path = stage_syntax_history(path, work)
        elif path.name == "avc_uhd_p_raster_intra_modes.sv":
            path = stage_local_modes(path, work)
        new_sources.append(path)
    return new_sources


def later_intra_vector(work, address, text, parsed, stock, rows, weight_source):
    stages, levels, *_ = parsed
    transform, *luma, chroma = [
        tuple(map(int, fields.split())) for fields in re.findall(rf"HAWKEYE_P_I8_{address} \w+ ([^\n]+)", text)
    ]
    states = {phase: stages[3, address, phase] for phase in ("skip", "type", "cbp", "qp", "residual", "terminate")}
    BASE.require(len(luma) == 4 and states["cbp"][3] >> 4 == 1, "expected native intra with a chroma DC pattern")
    modes = [entry[-1] for entry in luma]
    mode_word = sum(modes[2*(y//2) + x//2] << (4*(y*4 + x)) for y in range(4) for x in range(4))
    cbp = states["cbp"][3]
    pixels = RASTER.stock_macroblock(stock, address)
    tiles = b"".join(pixels[16*row+x:16*row+x+8] for y in (0, 8) for x in (0, 8) for row in range(y, y+8))
    pixels = tiles + pixels[256:]
    edges = HANDOFF.current_edges(stock, rows, address)
    _, luma_weights, _, cb_weights, cr_weights = weight_source.read_text().splitlines()[-1].split()
    block_levels = levels[3, address]
    previous = stages[3, address - 1, "terminate"][:3]
    path = work / f"private-p-intra-{address}-vectors.txt"
    with path.open("x") as stream:
        print(address, cbp & 15, cbp >> 4, chroma[-2], *states["qp"][3:], f"{mode_word:x}", file=stream)
        print(*states["skip"], file=stream)
        for state in (previous, states["type"], transform, chroma, states["qp"], states["residual"], states["terminate"]):
            print(*state[:3], file=stream)
        for block in BASE.block_references(block_levels, 3, cbp):
            print(*block, file=stream)
        print(edges.hex(), luma_weights, pixels.hex(), cb_weights, cr_weights, file=stream)
    return path, {"address": address, "xy": [address % 240, address // 240], "source_cabac_checkpoints": states,
                  "source_transform_context": 399 + transform[3], "source_luma_modes": modes,
                  "source_chroma_mode": chroma[-2], "source_transform_bits_range_offset": transform[:3],
                  "source_post_modes_bits_range_offset": chroma[:3], "source_nonzero_levels": len(block_levels),
                  "reconstructed_pixels_sha256": sha256(pixels).hexdigest(), "causal_edges_sha256": sha256(edges).hexdigest()}


def source_vectors(work, args, manifest, slices, cases, first_row):
    output = work / "private-p-native-picture-vectors.txt"
    windows = []
    with output.open("xb") as combined:
        for item in slices[:3]:
            start, count = item["first_mb"], min(item["last_mb"] + 1, COUNT)
            rbsp = BASE.row.original_nal(args.fixture, manifest, {"au": 3, "first_mb": start})
            offset = item["cabac_rbsp_byte_offset"]
            source = rbsp[offset:]
            BASE.require(sha256(source).hexdigest() == item["cabac_payload_sha256"], "source VCL payload changed")
            directory = work / f"slice-{item['slice_index']}"
            directory.mkdir()
            path, native = RASTER.vectors(directory, args.fixture, manifest, args.headers, cases, first_row, count,
                                          separate_addresses=INTRA_ADDRESSES, start=start, slice_payload=source)
            with path.open("rb") as stream:
                shutil.copyfileobj(stream, combined)
            path.unlink()
            end = cases[count - 1]["boundaries"]["terminate"]
            if count - 1 in FULL_ENDS:
                BASE.require(native == source and end[3] == 1, "complete native VCL must retain its positive end and full payload")
            windows.append({"first_mb": start, "last_mb": count - 1, "verified_cabac_payload_bytes": len(native),
                            "verified_cabac_payload_sha256": sha256(native).hexdigest(), "stock_terminate": end})
    return output, windows


def measure(work, executable, args, vectors, targets, cases, windows, slices, control):
    observations = []
    for gap, sealed in zip((0, 3), control["observations"], strict=True):
        path = work / f"gaps-{gap}.log"
        with path.open("w") as stream:
            subprocess.run([executable, args.reference, vectors, str(gap), *targets],
                           stdout=stream, check=True, timeout=1200)
        rows = 0
        restarted, ends, intra, edges = [], [], {}, {}
        per_slice = [Counter(), Counter(), Counter()]
        for line in path.read_text().splitlines():
            tag, *fields = line.split()
            if tag == "INTRA_EDGES":
                address, samples = map(int, fields)
                BASE.require(address == rows - 1 and samples == 64, "native intra edge publication changed")
                edges[address] = samples
                continue
            if tag == "NATIVE_TERMINATE":
                ends.append((rows - 1, *map(int, fields)))
                continue
            if tag == "NATIVE_RESTART":
                restarted.append(tuple(map(int, fields)))
                continue
            if tag == "INTRA":
                address, pixels, blocks, causal, stalls, cycles = map(int, fields)
                BASE.require((pixels, blocks, causal) == (384, 14, 75) and address in INTRA_ADDRESSES,
                             "embedded original intra had incomplete reconstruction")
                intra[address] = {"pixel_stall_cycles": stalls, "model_cycles": cycles}
            else:
                address, pixels, updates, reads, clamps, commits, _, _, _, _, cycles = map(int, fields)
                BASE.require(int(tag) == 3 and pixels == 384 and updates == len(cases[address]["updates"]),
                             "native inter MB output or MVD count changed")
                index = 0 if address < 3840 else 1 if address < 7920 else 2
                per_slice[index].update(reference_fetches=reads, clamped_reference_fetches=clamps,
                                        motion_context_commits=updates, syntax_context_commits=commits, model_cycles=cycles)
            BASE.require(address == rows, "restarted source raster changed absolute order")
            rows += 1
        BASE.require(rows == COUNT and tuple(intra) == INTRA_ADDRESSES and len(edges) == len(INTRA_ADDRESSES) - 1,
                     "native restart coverage is incomplete")
        expected_starts = [(s["first_mb"], 0, s["first_mb_y"], 0, 0, 9, 510, s["initial_cabac_offset"]) for s in slices[1:3]]
        expected_ends = [(window["last_mb"], *window["stock_terminate"][:4], window["verified_cabac_payload_bytes"],
                          224 if i == 0 else 416) for i, window in enumerate(windows[:2])]
        BASE.require(restarted == expected_starts and ends == expected_ends,
                     "CABAC restart arithmetic, availability, positive terminator or native drain differs")
        BASE.require(dict(per_slice[0]) == sealed["total_p_metrics"] and
                     sum(intra[address]["model_cycles"] for address in full.INTRA_ADDRESSES) == sealed["total_embedded_intra_model_cycles"],
                     "the sealed first-slice performance controls changed")
        observations.append({"configured_gap_cycles": gap, "absolute_macroblocks_verified": rows,
                             "native_reconstruction_samples_matched": rows * 384, "positive_terminate_observations": ends,
                             "slice_restart_observations": restarted, "embedded_intra_observations": intra,
                             "published_intra_edge_readbacks": edges, "inter_metrics_by_slice": [dict(stat) for stat in per_slice]})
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
    control_path = FULL / "sony-full-first-p-slice.json"
    control = json.loads(control_path.read_text())
    prefix = json.loads((RESUME/"sony-p-intra-resume-through-mb2697.json").read_text())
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
        probe(args.oracle_work, args.ffmpeg_archive, args.prefix)
    oracle = json.loads((args.oracle_work / "oracle-source.json").read_text())
    for key in ("ffmpeg_archive_sha256", "native_prefix_sha256"):
        BASE.require(oracle[key] == control["stock_oracle"][key], f"restart oracle changed {key}")
    log = args.oracle_work / "p-raster-probe.log"
    slices = inventory(picture_headers(args.headers, args.fixture, manifest), log)
    first_outside = [entry for item in slices for entry in item["outside_current_geometry"]]
    BASE.require(first_outside and first_outside[0]["address"] == COUNT, "unsupported source boundary changed")
    stock = RASTER.stock_rows(args.ffmpeg, args.prefix, manifest, (COUNT + 239)//240)
    rows = (COUNT + 239)//240
    first_path, first = HANDOFF.private_target(work, log, stock, rows, args.headers)
    coded_path, coded = adjacent.chroma.private_target(work, log, stock, rows, args.headers, prefix)
    adjacent_path, adjoining = adjacent.adjacent_target(work, log, stock, rows, coded_path)
    last_path, last = full.final_intra_target(work, log, stock, rows, coded_path)
    BASE.require(json.loads(json.dumps(last)) == control["last_intra"], "sealed last intra changed")
    parsed, text = RASTER.parse_source(log), log.read_text()
    later = [later_intra_vector(work, address, text, parsed, stock, rows, coded_path) for address in SECOND_INTRA]
    by_address = {item["address"]: item for item in (first, coded, adjoining, last, *(item for _, item in later))}
    cases = []
    for slice_info in slices[:3]:
        cursor = slice_info["first_mb"]
        end = min(slice_info["last_mb"], COUNT - 1)
        terminator = end if end in FULL_ENDS else None
        for address in (n for n in INTRA_ADDRESSES if cursor <= n <= end):
            cases.extend(RASTER.source_cases(log, stock, address, start=cursor, parsed=parsed))
            cases.append({"name": "I_8x8", "cbp": by_address[address]["source_cabac_checkpoints"]["cbp"][3], "transform": 1})
            cursor = address + 1
        cases.extend(RASTER.source_cases(log, stock, end + 1, start=cursor, terminating_address=terminator, parsed=parsed))
    del parsed, text, stock
    vectors, windows = source_vectors(work, args, manifest, slices, cases, first_row)
    BASE.require(windows[0]["verified_cabac_payload_sha256"] == control["cabac_payload_sha256"],
                 "sealed first VCL payload changed")
    picture_manifest = {"schema": "hawkeye-sony-au3-p-vcl-inventory-v1", "verified_access_unit": 3, "width": 3840, "height": 2160,
                        "stock_oracle": oracle, "slices": slices}
    inventory_path = work / "sony-p-picture-vcl-inventory.json"
    inventory_path.write_text(json.dumps(picture_manifest, indent=2) + "\n")
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    executable, compiled = RASTER.build(work, verilator, first_row["compiled_sources_sha256"], COUNT, extend_sources=extend_sources)
    fixtures = (first_path, coded_path, adjacent_path, last_path, *(path for path, _ in later))
    observations = measure(work, executable, args, vectors, fixtures, cases, windows, slices, control)
    starts = [{"address": s["first_mb"], "initial_cabac_offset": s["initial_cabac_offset"], "picture_y": s["first_mb_y"] * 16,
               "stock_checkpoints": cases[s["first_mb"]]["boundaries"], "effective_motion_partitions": cases[s["first_mb"]]["motion"]}
              for s in slices[1:3]]
    result = {"schema": "hawkeye-sony-native-p-slice-restart-v1", "result": "PASS", "verified_access_unit": 3,
              "last_verified_macroblock": COUNT - 1, "absolute_macroblocks_verified": COUNT,
              "sealed_first_slice_receipt_sha256": BASE.digest(control_path), "picture_inventory_sha256": BASE.digest(inventory_path),
              "stock_oracle": oracle, "native_windows": windows, "restart_targets": starts,
              "second_slice_intra": [item for _, item in later], "first_unsupported_source_macroblock": first_outside[0],
              "observations": observations, "compiled_sources_sha256": compiled,
              "integration_sources_sha256": {name: BASE.digest(HERE / name) for name in
                                             ("test_sony_p_slice_restart.py", "probe_p_picture.py", "picture_inventory.py", "stage_slice_restart.py")}}
    output = work / "sony-p-slice-restart.json"
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
