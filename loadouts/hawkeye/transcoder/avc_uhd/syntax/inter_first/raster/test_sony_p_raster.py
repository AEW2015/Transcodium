#!/usr/bin/env python3
"""Verify the original Sony P slice continuously through its first two rows."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
FULL = HERE.parent / "full_row"
sys.path.insert(0, str(FULL))
import test_sony_p_full_row as full
from probe_p_raster import probe
from stage_raster import TOP, stage_driver, stage_entropy, stage_tail, stage_top


ROW = full.row
SPLIT = ROW.SPLIT
BASE = full.BASE
FIRST_ROW = FULL / "sony-p-complete-first-row.json"
SHAPES = {**ROW.SHAPES, "P_8x8": (3, (0, 4, 8, 12))}


def stock_rows(ffmpeg, prefix, manifest, rows):
    output = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                                      "-f", "h264", "-i", prefix, "-map", "0:v:0", "-vf", f"crop=3840:{16 * rows}:0:0",
                                      "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1",
                                      "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"], timeout=30)
    display = sorted(range(4), key=lambda au: manifest["packets"][au]["display_index"])
    region_bytes = rows * 240 * 384
    BASE.require(len(output) == len(display) * region_bytes, "unmodified FFmpeg returned a different native frame count")
    offset = display.index(3) * region_bytes
    return output[offset:offset + region_bytes]


def stock_macroblock(surface, address):
    x, y = address % 240, address // 240
    rows = len(surface) // (240 * 384)
    return b"".join(surface[offset + pitch*(size*y + row) + size*x:offset + pitch*(size*y + row) + size*(x + 1)]
                    for offset, pitch, size in ((0, 3840, 16), (61440*rows, 1920, 8), (76800*rows, 1920, 8))
                    for row in range(size))


def parse_source(log):
    text = log.read_text()
    stages, levels, context_updates, motions, pixels, _ = SPLIT.read_probe(log)
    modes = {int(address): kind for address, kind in re.findall(r"HAWKEYE_P_ROW_TYPE (\d+) (\S+)", text)}
    skip_resolved = {int(address): tuple(map(int, fields.split()))
                     for address, fields in re.findall(r"HAWKEYE_P_RASTER_SKIP (\d+) ([^\n]+)", text)}
    subpartitions = {(int(address), int(part)): shape
                     for address, part, shape in re.findall(r"HAWKEYE_P_ROW_SUBPART (\d+) (\d+) (\S+)", text)}
    return stages, levels, context_updates, motions, pixels, modes, skip_resolved, subpartitions


def source_cases(log, surface, count, *, start=0, terminating_address=None, parsed=None):
    if parsed is None:
        parsed = parse_source(log)
    stages, levels, context_updates, motions, pixels, modes, skip_resolved, subpartitions = parsed
    cases = []
    for address in range(start, count):
        name = modes.get(address, "P_Skip")
        skip = stages[3, address, "skip"]
        end = stages[3, address, "terminate"]
        BASE.require(bool(skip[3]) == (name == "P_Skip") and bool(end[3]) == (address == terminating_address),
                     "unexpected source P_Skip or slice termination")
        if name == "P_Skip":
            ref, mv_x, mv_y, qp = skip_resolved[address]
            BASE.require(ref == 0 and not context_updates[3, address], "P_Skip reference or MVD syntax differs")
            boundaries = {"skip": skip, "type": skip[:3], "mvd": skip[:3], "cbp": (*skip[:3], 0), "tx": (*skip[:3], 0),
                          "qp": (*skip[:3], qp, 0), "residual": (*skip[:3], qp), "terminate": end}
            motion = [(0, 0, mv_x, mv_y)]
            type_code = 0
        else:
            type_code, partitions = SHAPES[name]
            if name == "P_8x8":
                BASE.require([subpartitions[address, index] for index in range(4)] == ["8x8"] * 4,
                             "observed a smaller P subpartition than the verified family")
            boundaries = {phase: stages[3, address, phase] for phase in ("skip", "type", "mvd", "cbp", "tx", "residual", "terminate")}
            boundaries["qp"] = stages.get((3, address, "qp"), (*boundaries["tx"][:3], boundaries["residual"][3], 0))
            motion = []
            for part in partitions:
                _, _, predicted_x, predicted_y, dx, dy = motions[3, address, 0, part]
                motion.append((dx, dy, predicted_x + dx, predicted_y + dy))
        motion.extend([(0, 0, 0, 0)] * (4 - len(motion)))
        cbp, transform = boundaries["cbp"][3], boundaries["tx"][3]
        BASE.require(not (cbp & 15) or transform == 1, "encountered unsupported coded luma 4x4")
        pred = [pixels[3, address, "PRED", plane] for plane in range(3)]
        recon = [pixels[3, address, "RECON", plane] for plane in range(3)]
        BASE.require(b"".join(recon) == stock_macroblock(surface, address),
                     f"instrumented and unmodified FFmpeg reconstructed different MB{address} pixels")
        if name == "P_Skip":
            BASE.require(pred == recon and not levels[3, address], "P_Skip should reconstruct only the predictor")
        cases.append({"name": name, "mb_type": type_code, "boundaries": boundaries, "cbp": cbp, "transform": transform,
                      "motion": motion, "pred": pred, "recon": recon, "updates": context_updates[3, address],
                      "blocks": BASE.block_references(levels[3, address], 3, cbp)})
    return cases


def vectors(work, fixture, manifest, headers, cases, prior, count, *, following_bits=None, separate_addresses=(), start=0, slice_payload=None):
    header_rows, qp_base, matrices, offsets = BASE.trace_sources(headers)
    header = header_rows[3]
    pps, poc, raw_type = (header[key] for key in ("pic_parameter_set_id", "pic_order_cnt_lsb", "slice_type"))
    slice_qp = qp_base[pps] + header["slice_qp_delta"]
    BASE.require((poc, raw_type, slice_qp, header["cabac_init_idc"]) == (3, 5, 21, 0), "unexpected original P slice header")
    if slice_payload is None:
        native = BASE.row.original_nal(fixture, manifest, {"au": 3, "first_mb": 0})
        prior_count = prior["cabac_window_byte_count"]
        origins = [offset for offset in range(56) if sha256(native[offset:offset + prior_count]).hexdigest() == prior["cabac_window_sha256"]]
        BASE.require(len(origins) == 1, "the sealed first row no longer locates the original CABAC starting byte")
        slice_payload = native[origins[0]:]
    last_bit = cases[count - 1]["boundaries"]["terminate"][0] if following_bits is None else following_bits
    length = (last_bit + 7) // 8
    cabac = slice_payload[:length]
    BASE.require(len(cabac) == length, "full raster native window is incomplete")
    output = work / "private-p-raster-vectors.txt"
    with output.open("x") as stream:
        for address in range(start, count):
            if address in separate_addresses:
                continue
            case = cases[address]
            x = address % 240
            left = cases[address - 1] if x else None
            top = cases[address - 240] if address - 240 >= start else None
            skip_context = 11 + sum(neighbor is not None and neighbor["name"] != "P_Skip" for neighbor in (left, top))
            skipped = case["name"] == "P_Skip"
            boundaries, motion, updates = case["boundaries"], case["motion"], case["updates"]
            BASE.require(boundaries["skip"][4] == skip_context, f"unexpected same-slice skip context at MB{address}")
            print(3, raw_type, slice_qp, int.from_bytes(cabac[:2], "big") >> 7, case["mb_type"], 5 if case["mb_type"] == 3 else 1,
                  *boundaries["type"][:3], *boundaries["mvd"][:3], *motion[0][2:],
                  cabac[:8].hex(), b"".join(case["pred"]).hex(), len(updates), file=stream)
            for update in updates:
                print(*update, file=stream)
            print(length - 8, case["cbp"], case["transform"], *boundaries["qp"][3:], *offsets[pps], file=stream)
            for phase in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*boundaries[phase][:3], file=stream)
            print(cabac[8:].hex(), *(matrices[pps][category].hex() for category in (7, 4, 5)), b"".join(case["recon"]).hex(), file=stream)
            for block in case["blocks"]:
                print(*block, file=stream)
            left_chroma, top_chroma = (neighbor["cbp"] >> 4 if neighbor else 0 for neighbor in (left, top))
            if skipped:
                cbp_context = 511
            elif case["cbp"] >> 4:
                cbp_context = 81 + (left_chroma == 2) + 2 * (top_chroma == 2)
            else:
                cbp_context = 77 + (left_chroma != 0) + 2 * (top_chroma != 0)
            transform_context = 399 + sum(neighbor["transform"] for neighbor in (left, top) if neighbor) if case["cbp"] & 15 else 511
            print(address, *motion[0][:2], *boundaries["skip"], *(value for part in motion[1:] for value in part),
                  cbp_context, transform_context, int(address + 1 == count and following_bits is None), file=stream)
    return output, cabac


def build(work, verilator, first_row_sources, macroblock_limit, *, extend_sources=None):
    toprow = SPLIT.toprow
    original_entropy, original_top = BASE.stage_entropy(BASE.SYNTAX / "pb_mb_type_replay_top.sv",
                                                        BASE.MVD / "sony_first_mvd_motion_tb.sv", work)
    original_driver = BASE.stage_driver(BASE.MOTION / "avc_uhd_inter_first_predict_tb.cpp", work)
    p_entropy, p_top = toprow.stage_entropy(original_entropy, work), toprow.stage_top(original_top, work)
    p_driver = toprow.stage_driver(original_driver, work)
    p_tail = toprow.stage_tail(SPLIT.RECON / "avc_cabac_inter_transform8_tail.sv", work)
    split_entropy, split_top = SPLIT.stage_entropy(p_entropy, work), SPLIT.stage_top(p_top, work)
    split_driver = SPLIT.stage_driver(p_driver, work)
    qpel_top, qpel_driver = ROW.qpel.stage_top(split_top, work), ROW.qpel.stage_driver(split_driver, work)
    row_entropy, row_top, row_driver = ROW.stage_entropy(split_entropy, work), ROW.stage_top(qpel_top, work), ROW.stage_driver(qpel_driver, work)
    row_predictor = ROW.stage_predictor(ROW.QPEL / "avc_uhd_inter_partition_qpel_predict.sv", work)
    first_entropy, first_top, first_driver = full.stage_entropy(row_entropy, work), full.stage_top(row_top, work), full.stage_driver(row_driver, work)
    first_predictor, first_motion = full.stage_predictor(row_predictor, work), full.stage_motion(full.ROW / "avc_cabac_p_row_motion.sv", work)
    generated = {path.name: path for path in (first_entropy, first_top, first_driver, first_predictor, first_motion, p_tail)}
    lookup = [FULL, full.ROW, ROW.QPEL, ROW.qpel.SPLIT, SPLIT.NEXT, SPLIT.RECON, BASE.MVD, BASE.MOTION, BASE.SYNTAX,
              BASE.SYNTAX / "native_first", BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC]
    references = []
    for name, expected in first_row_sources.items():
        paths = [generated[name]] if name in generated else [folder / name for folder in lookup if (folder / name).is_file()]
        BASE.require(len(paths) == 1 and BASE.digest(paths[0]) == expected, f"sealed first-row source differs: {name}")
        references.append(paths[0])
    sources = [stage_entropy(first_entropy, work), stage_top(first_top, work), stage_driver(first_driver, work, macroblock_limit),
               stage_tail(p_tail, work), HERE / "avc_uhd_p_raster_syntax_state.sv", HERE / "avc_cabac_p_raster_motion.sv"]
    sources.extend(path for path in references if path not in (first_entropy, first_top, first_driver, first_motion, p_tail) and
                   path.suffix != ".svh" and path.name != "avc_uhd_toprow_inter_state.sv")
    if extend_sources is not None:
        sources = extend_sources(work, sources)
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", work / "obj", "--top-module", TOP, f"-I{BASE.row.CABAC}", lint, *sources],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    sources.extend(path for path in references if path.suffix == ".svh")
    return work / "obj" / f"V{TOP}", {path.name: BASE.digest(path) for path in sources}


def measure(work, executable, reference, vectors, cases, control, count):
    results = []
    for gap, first_row in zip((0, 3), control["observations"], strict=True):
        path = work / f"gaps-{gap}.log"
        with path.open("w") as report:
            subprocess.run([executable, reference, vectors, str(gap)], stdout=report, check=True, timeout=300)
        prefix, added, shape_counts, stalls = Counter(), Counter(), Counter(), Counter()
        skip_observation = None
        for index, line in enumerate(path.read_text().splitlines()):
            au, mb, matched, mvd_updates, reads, clamps, tail, header_stall, coefficient_stall, end_stall, recon_stall, cycles = map(int, line.split())
            case = cases[index]
            BASE.require((au, mb, matched, mvd_updates) == (3, index, 384, len(case["updates"])), "unexpected native raster result")
            metrics = {"reference_fetches": reads, "clamped_reference_fetches": clamps, "mvd_context_commits": mvd_updates,
                       "header_and_residual_context_commits": tail, "model_cycles": cycles}
            if mb < 240:
                prefix.update(metrics)
            else:
                added.update(metrics)
                shape_counts[case["name"]] += 1
            if case["name"] == "P_Skip":
                BASE.require(not mvd_updates and not tail, "P_Skip retired unexpected coded syntax")
                if skip_observation is None:
                    skip_observation = {"macroblock_address": mb, "effective_mv_qpel": case["motion"][0][2:],
                                        "qp": case["boundaries"]["qp"][3], "samples_matched": matched,
                                        "stock_post_skip_bits_range_offset": case["boundaries"]["skip"][:3],
                                        "stock_post_terminate_bits_range_offset": case["boundaries"]["terminate"][:3], **metrics}
            stalls.update({"header": header_stall, "residual_block": coefficient_stall, "terminate": end_stall, "reconstruction": recon_stall})
        BASE.require(sum(shape_counts.values()) == count - 240 and (gap == 0 or all(stalls.values())), "incomplete next-row simulation")
        BASE.require(all(prefix[key] == first_row[key] for key in ("reference_fetches", "clamped_reference_fetches", "mvd_context_commits",
                                                                 "header_and_residual_context_commits")), "sealed first row changed")
        if count > 277:
            BASE.require(skip_observation and skip_observation["macroblock_address"] == 277, "first native P_Skip was not covered")
        results.append({"configured_gap_cycles": gap, "macroblocks_matched": count, "prediction_samples_matched": count * 384,
                        "reconstruction_samples_matched": count * 384, "residual_blocks_matched": count * 14,
                        "first_row": dict(prefix), "additional_macroblocks": count - 240, "additional_partition_types": dict(sorted(shape_counts.items())),
                        "additional_row": dict(added), "first_p_skip": skip_observation, "stall_cycles": dict(stalls)})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    oracle = parser.add_mutually_exclusive_group(required=True)
    oracle.add_argument("--oracle-work", type=lambda value: Path(value).resolve())
    oracle.add_argument("--ffmpeg-archive", type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--count", type=int, default=480)
    args = parser.parse_args()
    work = args.work
    work.mkdir(mode=0o700, parents=True)
    extended = args.count > 480
    boundary = json.loads((HERE / "sony-p-next-unsupported.json").read_text())["first_unsupported_macroblock"] if extended else None
    limit = boundary["address"] if boundary else 480
    BASE.require(241 <= args.count <= limit, "select a native prefix within the verified P inter source region")
    rows = max(2, (args.count + 239) // 240)
    first_row = json.loads(FIRST_ROW.read_text())
    origin = json.loads(SPLIT.toprow.SEALED.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    BASE.require(BASE.digest(manifest_path) == origin["packet_manifest_sha256"] and BASE.digest(args.reference) == origin["native_reference_i420_sha256"] and
                 BASE.digest(args.prefix) == origin["stock_oracle"]["native_prefix_sha256"], "expected the verified original inputs")
    if args.oracle_work is None:
        args.oracle_work = work / "oracle"
        args.oracle_work.mkdir()
        probe(args.oracle_work, args.ffmpeg_archive, args.prefix, rows - 1)
    source = json.loads((args.oracle_work / "oracle-source.json").read_text())
    BASE.require(source["ffmpeg_archive_sha256"] == origin["stock_oracle"]["ffmpeg_archive_sha256"] and
                 source["native_prefix_sha256"] == BASE.digest(args.prefix), "raster oracle is unpinned")
    stock = stock_rows(args.ffmpeg, args.prefix, manifest, rows)
    cb_begin, cr_begin = 61440 * rows, 76800 * rows
    row0 = stock[:61440] + stock[cb_begin:cb_begin + 15360] + stock[cr_begin:cr_begin + 15360]
    BASE.require(sha256(row0).hexdigest() == first_row["stock_row_i420_sha256"], "sealed first-row samples changed")
    expected = source_cases(args.oracle_work / "p-raster-probe.log", stock, args.count)
    fixture, cabac = vectors(work, args.fixture, manifest, args.headers, expected, first_row, args.count)
    if extended:
        two_row_path = HERE / "sony-p-raster-reconstruction.json"
        two_row = json.loads(two_row_path.read_text())
        BASE.require(sha256(cabac[:two_row["cabac_window_byte_count"]]).hexdigest() == two_row["cabac_window_sha256"] and
                     list(expected[479]["boundaries"]["terminate"][:3]) == two_row["last_stock_terminate_bits_range_offset"],
                     "the longer replay differs from the sealed original two-row window")
    executable, compiled = build(work, Path(shutil.which(args.verilator) or args.verilator).absolute(),
                                 first_row["compiled_sources_sha256"], limit)
    observed = measure(work, executable, args.reference, fixture, expected, first_row, args.count)
    output = work / "sony-p-raster-reconstruction.json"
    receipt = {
        "scope": "Original Sony AU3 P slice across its first row boundary and predictor-only P_Skip",
        "physical_hardware": False, "single_slice_start_per_schedule": True, "checkpoint_seeded": False,
        "source_first_row_receipt_sha256": BASE.digest(FIRST_ROW), "stock_oracle": source,
        "cabac_window_byte_count": len(cabac), "cabac_window_sha256": sha256(cabac).hexdigest(),
        "last_macroblock_address": args.count - 1, "last_stock_terminate_bits_range_offset": expected[args.count - 1]["boundaries"]["terminate"][:3],
        "stock_reference_region_sha256": sha256(b"".join(stock_macroblock(stock, index) for index in range(args.count))).hexdigest(),
        "first_second_row_macroblock": {"shape": expected[240]["name"], "motion": expected[240]["motion"][:2],
                                        "source_checkpoints": expected[240]["boundaries"]},
        "compiled_sources_sha256": compiled, "observations": observed,
    }
    if extended:
        receipt["scope"] = "Original Sony AU3 continuous raster inter reconstruction before the first intra macroblock"
        receipt["source_two_row_receipt_sha256"] = BASE.digest(two_row_path)
        receipt["first_unsupported_source_macroblock"] = boundary
    output.write_text(json.dumps(receipt, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
