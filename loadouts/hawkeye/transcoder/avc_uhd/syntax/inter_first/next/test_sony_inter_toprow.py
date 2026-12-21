#!/usr/bin/env python3
"""Replay original Sony P macroblocks 0 and 1 on one live CABAC state."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
RECON = HERE.parent / "reconstruct"
sys.path.insert(0, str(RECON))
import test_sony_inter_reconstruct as base
from probe_next_inter import probe
from stage_inter_toprow import TOP, stage_entropy, stage_tail, stage_top
from stage_inter_toprow_driver import stage as stage_driver


SEALED = RECON / "sony-native-inter-reconstruction.json"


def read_probe(log):
    stages, levels, contexts, motions, pixels = {}, defaultdict(dict), defaultdict(list), {}, {}
    for kind, raw in re.findall(r"HAWKEYE_NEXT_(CABAC|LEVEL|MVD_CONTEXT|MVD|PRED|RECON) ([^\n]+)", log.read_text()):
        poc, mb_x, *fields = raw.split()
        key = int(poc), int(mb_x)
        if kind == "CABAC":
            phase, *values = fields
            row, entry, value = stages, (*key, phase), tuple(map(int, values))
        elif kind == "MVD_CONTEXT":
            contexts[key].append(tuple(map(int, fields)))
            continue
        elif kind == "MVD":
            row, entry, value = motions, key, tuple(map(int, fields))
        elif kind == "LEVEL":
            category, block, scan, value = map(int, fields)
            row, entry = levels[key], (key[0], category, block, scan)
        else:
            plane, samples = fields
            row, entry, value = pixels, (*key, kind, int(plane)), bytes.fromhex(samples)
        base.require(row.setdefault(entry, value) == value, "inconsistent source-pinned FFmpeg trace")
    return stages, levels, contexts, motions, pixels


def stock_macroblocks(ffmpeg, prefix, manifest):
    result = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                                      "-f", "h264", "-i", prefix, "-map", "0:v:0", "-vf", "crop=32:16:0:0",
                                      "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1",
                                      "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"], timeout=30)
    display = sorted(range(4), key=lambda au: manifest["packets"][au]["display_index"])
    picture_size = 768
    base.require(len(result) == picture_size * len(display), "stock prefix decode returned the wrong frame count")
    start = picture_size * display.index(3)
    frame = result[start:start + picture_size]
    return [b"".join(frame[offset + width*(2*row + column):offset + width*(2*row + column + 1)]
                     for offset, width in ((0, 16), (512, 8), (640, 8)) for row in range(width))
            for column in (0, 1)]


def vectors(work, fixture, manifest, headers, log, original, stock):
    stages, levels, contexts, motions, pixels = read_probe(log)
    headers_by_au, qp_base, matrices, offsets = base.trace_sources(headers)
    header = headers_by_au[3]
    pps, poc, raw_type = (header[key] for key in ("pic_parameter_set_id", "pic_order_cnt_lsb", "slice_type"))
    slice_qp = qp_base[pps] + header["slice_qp_delta"]
    base.require((poc, raw_type, slice_qp) == (3, 5, 21) and header["cabac_init_idc"] == 0,
                 "expected the original Sony P slice")
    stock_case = next(case for case in original["exact_source_references"] if case["native_au"] == 3)
    mvd = json.loads(base.MVD_RECEIPT.read_text())
    payload_hash = next(case["cabac_payload_sha256"] for case in mvd["independent_context_checkpoints"] if case["native_au"] == 3)
    native = base.row.original_nal(fixture, manifest, {"au": 3, "first_mb": 0})
    starts = [i for i in range(56) if sha256(native[i:i + 8]).hexdigest() == payload_hash]
    base.require(len(starts) == 1, "sealed CABAC input window no longer identifies the original slice")
    length = (stages[poc, 1, "terminate"][0] + 7) // 8
    cabac = native[starts[0]:starts[0] + length]
    base.require(len(cabac) == length and sha256(cabac[:stock_case["cabac_aligned_byte_count"]]).hexdigest() ==
                 stock_case["cabac_window_sha256"], "continuous source CABAC bytes differ from the verified first macroblock")
    evidence = []
    vector_file = work / "private-inter-toprow-vectors.txt"
    with vector_file.open("x") as stream:
        for mb_x in (0, 1):
            checkpoints = {stage: stages[poc, mb_x, stage]
                           for stage in ("skip", "type", "mvd", "cbp", "tx", "qp", "residual", "terminate")}
            base.require(checkpoints["skip"][3:5] == (0, 11 + mb_x) and checkpoints["type"][3:] == (0, 1, 1) and
                         checkpoints["mvd"][3] == 0 and checkpoints["cbp"][3] == 15 and checkpoints["tx"][3] == 1 and
                         checkpoints["qp"][3:] == (18, -3 if mb_x == 0 else 0) and checkpoints["terminate"][3] == 0,
                         "unexpected partition or residual features in the original P macroblock")
            if mb_x == 0:
                for phase in stock_case["stock_cabac_checkpoints"]:
                    bounds = stock_case["stock_cabac_checkpoints"][phase]
                    base.require(list(checkpoints[phase][:len(bounds)]) == bounds, f"first macroblock {phase} state differs")
            pred = [pixels[poc, mb_x, "PRED", plane] for plane in range(3)]
            recon = [pixels[poc, mb_x, "RECON", plane] for plane in range(3)]
            base.require(b"".join(recon) == stock[mb_x] and [len(plane) for plane in pred] == [256, 64, 64],
                         "instrumented and unmodified stock oracle pixel results differ")
            commits = contexts[poc, mb_x]
            ref_list, subblock, left_x_abs, left_y_abs, pred_x, pred_y, mvd_x, mvd_y = motions[poc, mb_x]
            motion_x, motion_y = checkpoints["mvd"][4:6]
            base.require((ref_list, subblock) == (0, 0) and (motion_x, motion_y) == (pred_x + mvd_x, pred_y + mvd_y),
                         "independent source motion derivation differs")
            print(3, raw_type, slice_qp, int.from_bytes(cabac[:2], "big") >> 7, 0, 1,
                  *checkpoints["type"][:3], *checkpoints["mvd"][:3], motion_x, motion_y,
                  cabac[:8].hex(), b"".join(pred).hex(), len(commits), file=stream)
            for commit in commits:
                print(*commit, file=stream)
            print(length - 8, checkpoints["cbp"][3], checkpoints["tx"][3], *checkpoints["qp"][3:], *offsets[pps], file=stream)
            for phase in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*checkpoints[phase][:3], file=stream)
            print(cabac[8:].hex(), *(matrices[pps][category].hex() for category in (7, 4, 5)),
                  b"".join(recon).hex(), file=stream)
            blocks = base.block_references(levels[poc, mb_x], poc, checkpoints["cbp"][3])
            for block in blocks:
                print(*block, file=stream)
            print(mb_x, mvd_x, mvd_y, *checkpoints["skip"], file=stream)
            evidence.append({"macroblock_x": mb_x, "stock_cabac_checkpoints": checkpoints,
                             "stock_motion_predictor_qpel": [pred_x, pred_y], "stock_mvd_qpel": [mvd_x, mvd_y],
                             "stock_neighbor_absolute_mvd_sum": [left_x_abs, left_y_abs],
                             "stock_mvd_context_commits": commits, "stock_nonzero_levels": sum(block[1].bit_count() for block in blocks),
                             "stock_prediction_plane_sha256": [sha256(plane).hexdigest() for plane in pred],
                             "stock_reconstruction_plane_sha256": [sha256(plane).hexdigest() for plane in recon]})
    observed_b = {stage: stages[30, 1, stage] for stage in ("skip", "type", "cbp", "tx", "qp", "residual", "terminate")}
    return vector_file, sha256(cabac).hexdigest(), length, evidence, observed_b


def build(work, verilator, prior_sources):
    entropy, outer = base.stage_entropy(base.SYNTAX / "pb_mb_type_replay_top.sv",
                                        base.MVD / "sony_first_mvd_motion_tb.sv", work)
    driver = base.stage_driver(base.MOTION / "avc_uhd_inter_first_predict_tb.cpp", work)
    original_tail = RECON / "avc_cabac_inter_transform8_tail.sv"
    generated = {path.name: path for path in (entropy, outer, driver)}
    lookup = [RECON, base.MVD, base.MOTION, base.SYNTAX, base.SYNTAX / "native_first",
              base.AVC, base.AVC / "residual", base.row.CABAC]
    sealed_sources = []
    for name, expected in prior_sources.items():
        paths = [generated[name]] if name in generated else [folder / name for folder in lookup if (folder / name).is_file()]
        base.require(len(paths) == 1 and base.digest(paths[0]) == expected, f"sealed reconstruction source differs: {name}")
        sealed_sources.append(paths[0])
    sources = [stage_entropy(entropy, work), stage_top(outer, work), stage_tail(original_tail, work),
               stage_driver(driver, work), HERE / "avc_uhd_toprow_inter_state.sv"]
    sources.extend(path for path in sealed_sources if path not in (entropy, outer, driver, original_tail) and path.suffix != ".svh")
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(base.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", work / "obj", "--top-module", TOP, f"-I{base.row.CABAC}", lint, *sources],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    sources.extend(path for path in sealed_sources if path.suffix == ".svh")
    return work / "obj" / f"V{TOP}", {path.name: base.digest(path) for path in sources}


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
    prior = json.loads(SEALED.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    base.require(base.digest(manifest_path) == prior["packet_manifest_sha256"] and
                 base.digest(args.reference) == prior["native_reference_i420_sha256"] and
                 base.digest(args.prefix) == prior["stock_oracle"]["native_prefix_sha256"], "expected the verified source inputs")
    stock = stock_macroblocks(args.ffmpeg, args.prefix, manifest)
    if args.oracle_work is None:
        args.oracle_work = work / "oracle"
        args.oracle_work.mkdir()
        probe(args.oracle_work, args.ffmpeg_archive, args.prefix)
    oracle_source = json.loads((args.oracle_work / "oracle-source.json").read_text())
    base.require(oracle_source["ffmpeg_archive_sha256"] == prior["stock_oracle"]["ffmpeg_archive_sha256"] and
                 oracle_source["native_prefix_sha256"] == base.digest(args.prefix), "next-macroblock oracle is unpinned")
    fixture, cabac_hash, cabac_length, reference, b_observed = vectors(
        work, args.fixture, manifest, args.headers, args.oracle_work / "next-probe.log", prior, stock)
    executable, compiled = build(work, Path(shutil.which(args.verilator) or args.verilator).absolute(),
                                 prior["compiled_sources_sha256"])
    runs = []
    for gap in (0, 3):
        output = subprocess.check_output([executable, args.reference, fixture, str(gap)], text=True, timeout=40)
        (work / f"gaps-{gap}.log").write_text(output)
        results = []
        for line in output.splitlines():
            au, x, pixels, mvd_commits, reads, clamps, tail_commits, *stalls = map(int, line.split())
            base.require((au, pixels, mvd_commits, reads, clamps) == {0: (3, 384, 2, 384, 0), 1: (3, 384, 18, 9728, 0)}[x] and
                         (all(stalls) if gap else not any(stalls)), "expected uninterrupted original P macroblock results")
            results.append({"macroblock_x": x, "prediction_pixels_matched": pixels, "reconstruction_pixels_matched": pixels,
                            "residual_blocks_matched": 14, "reference_fetches": reads, "mvd_context_commits": mvd_commits,
                            "residual_and_header_context_commits": tail_commits,
                            "stall_cycles": dict(zip(("header", "residual_block", "terminate", "reconstruction"), stalls, strict=True))})
        base.require([result["macroblock_x"] for result in results] == [0, 1], "expected exactly two consecutive macroblocks")
        runs.append({"configured_gap_cycles": gap, "macroblocks": results})
    output = work / "sony-toprow-inter.json"
    output.write_text(json.dumps({
        "scope": "Two consecutive original Sony P macroblocks through live CABAC and reconstruction",
        "native_au": 3, "physical_hardware": False, "single_slice_start_per_schedule": True, "checkpoint_seeded": False,
        "sealed_first_reconstruction_receipt_sha256": base.digest(SEALED), "stock_oracle": oracle_source,
        "cabac_window_byte_count": cabac_length, "cabac_window_sha256": cabac_hash,
        "exact_source_references": reference, "compiled_sources_sha256": compiled, "observations": runs,
        "source_observation_only_b_au1_macroblock_1": b_observed,
    }, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
