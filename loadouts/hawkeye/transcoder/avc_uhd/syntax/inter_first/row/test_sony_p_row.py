#!/usr/bin/env python3
"""Inventory the first Sony P row and replay its contiguous rectangular prefix."""

import argparse
from collections import Counter
from hashlib import sha256
from itertools import chain
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
QPEL = HERE.parent / "qpel"
sys.path.insert(0, str(QPEL))
import test_sony_p_split_qpel as qpel
from probe_p_row import probe
from stage_p_row import TOP, stage_driver, stage_entropy, stage_predictor, stage_top


SPLIT = qpel.split
BASE = SPLIT.BASE
SEALED = QPEL / "sony-p-split-qpel-reconstruction.json"
SHAPES = {"P_L0_16x16": (0, (0,)), "P_L0_L0_16x8": (1, (0, 8)), "P_L0_L0_8x16": (2, (0, 4))}


def stock_row(ffmpeg, prefix, manifest):
    raw = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                                    "-f", "h264", "-i", prefix, "-map", "0:v:0", "-vf", "crop=3840:16:0:0",
                                    "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1",
                                    "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"], timeout=30)
    display = sorted(range(4), key=lambda au: manifest["packets"][au]["display_index"])
    row_bytes = 240 * 384
    BASE.require(len(raw) == len(display) * row_bytes, "stock decoder changed the original prefix picture count")
    offset = display.index(3) * row_bytes
    return raw[offset:offset + row_bytes]


def block_pixels(row, mb):
    return b"".join(row[offset + pitch*y + size*mb:offset + pitch*y + size*(mb + 1)]
                    for offset, pitch, size in ((0, 3840, 16), (61440, 1920, 8), (76800, 1920, 8))
                    for y in range(size))


def inventory(log, row, oracle_source):
    text = log.read_text()
    stages, levels, contexts, motions, pixels, _ = SPLIT.read_probe(log)
    types = {int(x): kind for x, kind in re.findall(r"HAWKEYE_P_ROW_TYPE (\d+) (\S+)", text)}
    subparts = {(int(x), int(part)): shape for x, part, shape in re.findall(r"HAWKEYE_P_ROW_SUBPART (\d+) (\d+) (\S+)", text)}
    records = []
    for x in range(240):
        skip = stages[3, x, "skip"]
        if skip[3]:
            records.append({"macroblock_x": x, "type": "P_Skip", "skip_checkpoint": skip})
            continue
        kind = types[x]
        data = {phase: stages[3, x, phase] for phase in ("skip", "type", "mvd", "cbp", "tx", "residual", "terminate")}
        qp_state = stages.get((3, x, "qp"), (*data["tx"][:3], data["residual"][3], 0))
        data["qp"] = qp_state
        cbp = data["cbp"][3]
        BASE.require(b"".join(pixels[3, x, "RECON", plane] for plane in range(3)) == block_pixels(row, x),
                     f"instrumented and unmodified first-row pixels differ at macroblock {x}")
        mode = {"macroblock_x": x, "type": kind, "cbp": cbp, "luma_transform_size": (8 if data["tx"][3] else 4) if cbp & 15 else None,
                "qp": qp_state[3], "qp_delta": qp_state[4], "nonzero_levels": len(levels[3, x]),
                "post_motion_bits_range_offset": data["mvd"][:3], "post_terminate_bits_range_offset": data["terminate"][:3]}
        if kind == "P_8x8":
            mode["subpartitions"] = [subparts[x, part] for part in range(4)]
            mode["mv_records"] = [motions[3, x, 0, part] for part in (0, 4, 8, 12)]
        records.append(mode)
    summary = Counter(mode["type"] for mode in records)
    BASE.require(summary == {"P_L0_16x16": 165, "P_L0_L0_16x8": 38, "P_L0_L0_8x16": 36, "P_8x8": 1},
                 "the original source row type inventory changed")
    boundary = next(mode for mode in records if mode["type"] not in SHAPES or mode["luma_transform_size"] == 4)
    report = {"scope": "First macroblock row of original Sony UHD P AU3", "native_au": 3, "macroblock_y": 0,
              "macroblocks": 240, "type_counts": dict(sorted(summary.items())),
              "luma_8x8_macroblocks": sum(mode["luma_transform_size"] == 8 for mode in records),
              "luma_4x4_macroblocks": sum(mode["luma_transform_size"] == 4 for mode in records),
              "chroma_ac_macroblocks": sum(mode["cbp"] >> 4 == 2 for mode in records),
              "zero_coded_pattern_macroblocks": [mode["macroblock_x"] for mode in records if mode["cbp"] == 0],
              "first_nonrectangular_macroblock": boundary, "stock_source": oracle_source,
              "unmodified_ffmpeg_row_i420_sha256": sha256(row).hexdigest(), "per_macroblock": records}
    return report, (stages, levels, contexts, motions, pixels)


def vectors(work, fixture, manifest, headers, sealed, report, trace, count, shapes=SHAPES, motion_slots=2):
    stages, levels, contexts, motions, pixels = trace
    headers_by_au, qp_base, matrices, offsets = BASE.trace_sources(headers)
    header = headers_by_au[3]
    pps, poc, raw_type = (header[key] for key in ("pic_parameter_set_id", "pic_order_cnt_lsb", "slice_type"))
    slice_qp = qp_base[pps] + header["slice_qp_delta"]
    BASE.require((poc, raw_type, slice_qp) == (3, 5, 21) and header["cabac_init_idc"] == 0 and
                 header["disable_deblocking_filter_idc"] == 1, "expected the verified original P slice")
    native = BASE.row.original_nal(fixture, manifest, {"au": 3, "first_mb": 0})
    initial = sealed["cabac_window_byte_count"]
    starts = [i for i in range(56) if sha256(native[i:i + initial]).hexdigest() == sealed["cabac_window_sha256"]]
    BASE.require(len(starts) == 1, "verified initial CABAC window did not locate the original source")
    length = (stages[3, count - 1, "terminate"][0] + 7) // 8
    cabac = native[starts[0]:starts[0] + length]
    BASE.require(len(cabac) == length, "original CABAC window is too short")
    output = work / "private-p-row-vectors.txt"
    previous_chroma = previous_transform = 0
    with output.open("x") as stream:
        for case in report["per_macroblock"][:count]:
            x = case["macroblock_x"]
            type_code, partitions = shapes[case["type"]]
            boundaries = {phase: stages[3, x, phase] for phase in ("skip", "type", "mvd", "cbp", "tx", "residual", "terminate")}
            qp = stages.get((3, x, "qp"), (*boundaries["tx"][:3], case["qp"], 0))
            if x < 3:
                for phase, original in sealed["stock_source_checkpoints"][x].items():
                    BASE.require(list(qp if phase == "qp" else boundaries[phase]) == original,
                                 f"sealed quarter-pel source checkpoint differs at macroblock {x}")
            BASE.require(boundaries["terminate"][3] == 0 and boundaries["skip"][3:5] == (0, 11 if x == 0 else 12) and
                         case["luma_transform_size"] != 4, "unsupported first-row syntax")
            pred = [pixels[3, x, "PRED", plane] for plane in range(3)]
            recon = [pixels[3, x, "RECON", plane] for plane in range(3)]
            motion = []
            for block in partitions:
                _, _, mv_pred_x, mv_pred_y, dx, dy = motions[3, x, 0, block]
                motion.append((dx, dy, mv_pred_x + dx, mv_pred_y + dy))
            BASE.require(len(motion) <= motion_slots, "not enough motion slots for the source partition shape")
            motion.extend([(0, 0, 0, 0)] * (motion_slots - len(motion)))
            direction = 5 if type_code == 3 else 1
            print(3, raw_type, slice_qp, int.from_bytes(cabac[:2], "big") >> 7, type_code, direction,
                  *boundaries["type"][:3], *boundaries["mvd"][:3], *motion[0][2:],
                  cabac[:8].hex(), b"".join(pred).hex(), len(contexts[3, x]), file=stream)
            for commit in contexts[3, x]:
                print(*commit, file=stream)
            cbp, transform = case["cbp"], boundaries["tx"][3]
            print(length - 8, cbp, transform, *qp[3:], *offsets[pps], file=stream)
            for phase in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*(qp if phase == "qp" else boundaries[phase])[:3], file=stream)
            print(cabac[8:].hex(), *(matrices[pps][category].hex() for category in (7, 4, 5)), b"".join(recon).hex(), file=stream)
            for block in BASE.block_references(levels[3, x], poc, cbp):
                print(*block, file=stream)
            chroma = cbp >> 4
            cbp_context = 81 + (previous_chroma == 2) if chroma else 77 + (previous_chroma != 0)
            transform_context = 399 + previous_transform if cbp & 15 else 511
            print(x, *motion[0][:2], *boundaries["skip"], *chain.from_iterable(motion[1:]), cbp_context, transform_context,
                  int(x + 1 == count), file=stream)
            previous_chroma, previous_transform = chroma, transform
    return output, cabac


def build(work, verilator, sealed_sources):
    initial_entropy, initial_top = BASE.stage_entropy(BASE.SYNTAX / "pb_mb_type_replay_top.sv",
                                                      BASE.MVD / "sony_first_mvd_motion_tb.sv", work)
    initial_driver = BASE.stage_driver(BASE.MOTION / "avc_uhd_inter_first_predict_tb.cpp", work)
    toprow = SPLIT.toprow
    p_entropy, p_top = toprow.stage_entropy(initial_entropy, work), toprow.stage_top(initial_top, work)
    p_driver = toprow.stage_driver(initial_driver, work)
    p_tail = toprow.stage_tail(SPLIT.RECON / "avc_cabac_inter_transform8_tail.sv", work)
    split_entropy, split_top = SPLIT.stage_entropy(p_entropy, work), SPLIT.stage_top(p_top, work)
    split_driver = SPLIT.stage_driver(p_driver, work)
    qpel_top, qpel_driver = qpel.stage_top(split_top, work), qpel.stage_driver(split_driver, work)
    generated = {path.name: path for path in (split_entropy, qpel_top, qpel_driver, p_tail)}
    lookup = [QPEL, qpel.SPLIT, SPLIT.NEXT, SPLIT.RECON, BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first",
              BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC]
    references = []
    for name, expected in sealed_sources.items():
        paths = [generated[name]] if name in generated else [folder / name for folder in lookup if (folder / name).is_file()]
        BASE.require(len(paths) == 1 and BASE.digest(paths[0]) == expected, f"sealed quarter-pel source differs: {name}")
        references.append(paths[0])
    prior_predictor = QPEL / "avc_uhd_inter_partition_qpel_predict.sv"
    sources = [stage_entropy(split_entropy, work), stage_top(qpel_top, work), stage_driver(qpel_driver, work),
               stage_predictor(prior_predictor, work), HERE / "avc_cabac_p_row_motion.sv"]
    sources.extend(path for path in references if path not in (split_entropy, qpel_top, qpel_driver, prior_predictor) and
                   path.suffix != ".svh" and path.name != "avc_cabac_p_toprow_part_motion.sv")
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", work / "obj", "--top-module", TOP, f"-I{BASE.row.CABAC}", lint, *sources],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    sources.extend(path for path in references if path.suffix == ".svh")
    return work / "obj" / f"V{TOP}", {path.name: BASE.digest(path) for path in sources}


def measure(work, executable, reference, vector_file, count, report, contexts):
    observations = []
    for gap in (0, 3):
        log = work / f"gaps-{gap}.log"
        with log.open("w") as output:
            subprocess.run([executable, reference, vector_file, str(gap)], stdout=output, check=True, timeout=300)
        sizes, chroma, sums, stalls = Counter(), Counter(), Counter(), Counter()
        for index, line in enumerate(log.read_text().splitlines()):
            au, x, pixels, mvd, reads, clamps, tail, *gaps = map(int, line.split())
            BASE.require((au, x, pixels, mvd) == (3, index, 384, len(contexts[3, index])), "unexpected row replay output")
            mode = report["per_macroblock"][x]
            sizes[mode["type"]] += 1
            chroma[str(mode["cbp"] >> 4)] += 1
            sums.update({"reference_fetches": reads, "clamped_reference_fetches": clamps,
                         "mvd_context_commits": mvd, "header_and_residual_context_commits": tail})
            stalls.update(dict(zip(("header", "residual_block", "terminate", "reconstruction"), gaps, strict=True)))
        BASE.require(sum(sizes.values()) == count and (all(stalls.values()) if gap else not any(stalls.values())),
                     "incomplete rectangular row replay or stalls")
        observations.append({"configured_gap_cycles": gap, "macroblocks_matched": count, "prediction_pixels_matched": count * 384,
                             "reconstruction_pixels_matched": count * 384, "residual_blocks_matched": count * 14,
                             "partition_type_counts": dict(sorted(sizes.items())), "chroma_pattern_counts": dict(sorted(chroma.items())),
                             **sums, "stall_cycles": dict(stalls)})
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    oracle = parser.add_mutually_exclusive_group(required=True)
    oracle.add_argument("--oracle-work", type=lambda value: Path(value).resolve())
    oracle.add_argument("--ffmpeg-archive", type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--count", type=int)
    args = parser.parse_args()
    work = args.work
    work.mkdir(mode=0o700, parents=True)
    first = json.loads(SPLIT.toprow.SEALED.read_text())
    sealed = json.loads(SEALED.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    BASE.require(BASE.digest(manifest_path) == first["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == first["native_reference_i420_sha256"] and
                 BASE.digest(args.prefix) == first["stock_oracle"]["native_prefix_sha256"], "expected verified original inputs")
    if args.oracle_work is None:
        args.oracle_work = work / "oracle"
        args.oracle_work.mkdir()
        probe(args.oracle_work, args.ffmpeg_archive, args.prefix)
    source = json.loads((args.oracle_work / "oracle-source.json").read_text())
    BASE.require(source["ffmpeg_archive_sha256"] == first["stock_oracle"]["ffmpeg_archive_sha256"] and
                 source["native_prefix_sha256"] == BASE.digest(args.prefix), "first-row oracle is unpinned")
    stock = stock_row(args.ffmpeg, args.prefix, manifest)
    report, trace = inventory(args.oracle_work / "p-row-probe.log", stock, source)
    inventory_path = work / "sony-p-row-source-inventory.json"
    inventory_path.write_text(json.dumps(report, indent=2) + "\n")
    boundary = report["first_nonrectangular_macroblock"]["macroblock_x"]
    count = args.count if args.count is not None else boundary
    BASE.require(4 <= count <= boundary, "requested count must end within the supported rectangular prefix")
    vector_file, cabac = vectors(work, args.fixture, manifest, args.headers, sealed, report, trace, count)
    executable, compiled = build(work, Path(shutil.which(args.verilator) or args.verilator).absolute(), sealed["compiled_sources_sha256"])
    observations = measure(work, executable, args.reference, vector_file, count, report, trace[2])
    output = work / "sony-p-row-rectangular-reconstruction.json"
    output.write_text(json.dumps({
        "scope": "First uninterrupted rectangular macroblocks of the original Sony AU3 P row",
        "physical_hardware": False, "single_slice_start_per_schedule": True, "checkpoint_seeded": False,
        "first_macroblock_x": 0, "last_macroblock_x": count - 1, "first_unsupported_macroblock_x": boundary,
        "sealed_qpel_reconstruction_receipt_sha256": BASE.digest(SEALED), "source_inventory_sha256": BASE.digest(inventory_path),
        "cabac_window_byte_count": len(cabac), "cabac_window_sha256": sha256(cabac).hexdigest(),
        "last_stock_terminate_bits_range_offset": trace[0][3, count - 1, "terminate"][:3],
        "stock_reconstruction_sha256": sha256(b"".join(block_pixels(stock, x) for x in range(count))).hexdigest(),
        "compiled_sources_sha256": compiled, "observations": observations,
    }, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
