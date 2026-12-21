#!/usr/bin/env python3
"""Check the original P 8x16 split after two uninterrupted reconstructed macroblocks."""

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
INTER = HERE.parent
NEXT = INTER / "next"
RECON = INTER / "reconstruct"
sys.path[:0] = [str(NEXT), str(RECON), str(INTER)]
import test_sony_inter_toprow as toprow
from probe_p_split import probe
import sony_inter_prediction as software_motion
from stage_p_split import TOP, stage_entropy, stage_top
from stage_p_split_driver import stage as stage_driver


BASE = toprow.base
SEALED = NEXT / "sony-toprow-inter.json"


def read_probe(log):
    stages, levels, contexts, motions, pixels, resolved = {}, defaultdict(dict), defaultdict(list), {}, {}, {}
    names = r"(?:HAWKEYE_NEXT_(CABAC|LEVEL|MVD_CONTEXT|MVD|PRED|RECON)|HAWKEYE_P_SPLIT_(RESOLVED))"
    for top_kind, split_kind, raw in re.findall(names + r" ([^\n]+)", log.read_text()):
        if split_kind:
            part, shape, l0, count, weighted, ref, ref_poc, x, y, l1 = map(int, raw.split())
            BASE.require((shape, l0, count, weighted, ref, ref_poc, l1) == (1, 1, 1, 0, 0, 65536, 0),
                         "expected original P_L0_L0_8x16 with its single unweighted AU0 reference")
            BASE.require(resolved.setdefault(part, (x, y)) == (x, y), "source resolved inconsistent motion")
            continue
        poc, mb_x, *fields = raw.split()
        key = int(poc), int(mb_x)
        if top_kind == "CABAC":
            phase, *values = fields
            row, entry, value = stages, (*key, phase), tuple(map(int, values))
        elif top_kind == "MVD_CONTEXT":
            contexts[key].append(tuple(map(int, fields)))
            continue
        elif top_kind == "MVD":
            ref_list, block, *values = map(int, fields)
            row, entry, value = motions, (*key, ref_list, block), tuple(values)
        elif top_kind == "LEVEL":
            category, block, scan, value = map(int, fields)
            row, entry = levels[key], (key[0], category, block, scan)
        else:
            plane, samples = fields
            row, entry, value = pixels, (*key, top_kind, int(plane)), bytes.fromhex(samples)
        BASE.require(row.setdefault(entry, value) == value, "inconsistent source-pinned FFmpeg trace")
    return stages, levels, contexts, motions, pixels, resolved


def stock_macroblocks(ffmpeg, prefix, manifest):
    stock = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                                     "-f", "h264", "-i", prefix, "-map", "0:v:0", "-vf", "crop=48:16:0:0",
                                     "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1",
                                     "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"], timeout=30)
    display = sorted(range(4), key=lambda au: manifest["packets"][au]["display_index"])
    size = 1152
    BASE.require(len(stock) == size * len(display), "stock decode returned the wrong picture count")
    begin = size * display.index(3)
    frame = stock[begin:begin + size]
    return [b"".join(frame[offset + width*(3*row + column):offset + width*(3*row + column + 1)]
                     for offset, width in ((0, 16), (768, 8), (960, 8)) for row in range(width))
            for column in range(3)]


def verify_fractional_predictions(reference, meta, expected):
    data = reference.read_bytes()
    start = 0
    for plane, (width, height) in enumerate(software_motion.DIMENSIONS):
        surface = data[start:start + width*height]
        start += width * height
        sampler, size, units = (software_motion.luma, 16, 4) if plane == 0 else (software_motion.chroma, 8, 8)
        estimate = bytearray()
        for y in range(size):
            for x in range(size):
                move_x, move_y = meta[x // (size // 2)]["resulting_mv_qpel"]
                estimate.append(sampler(surface, width, height, (2*size + x)*units + move_x, y*units + move_y))
        BASE.require(estimate == expected[plane], f"independent fractional predictor differs on plane {plane}")


def vectors(work, fixture, manifest, headers, log, sealed, stock, reference):
    stages, levels, contexts, motions, pixels, resolved = read_probe(log)
    headers_by_au, qp_base, matrices, offsets = BASE.trace_sources(headers)
    header = headers_by_au[3]
    pps, poc, raw_type = (header[key] for key in ("pic_parameter_set_id", "pic_order_cnt_lsb", "slice_type"))
    slice_qp = qp_base[pps] + header["slice_qp_delta"]
    BASE.require((poc, raw_type, slice_qp) == (3, 5, 21) and header["cabac_init_idc"] == 0,
                 "expected the verified Sony AU3 P slice")
    mvd = json.loads(BASE.MVD_RECEIPT.read_text())
    short_hash = next(case["cabac_payload_sha256"] for case in mvd["independent_context_checkpoints"] if case["native_au"] == 3)
    native = BASE.row.original_nal(fixture, manifest, {"au": 3, "first_mb": 0})
    origins = [i for i in range(56) if sha256(native[i:i + 8]).hexdigest() == short_hash]
    BASE.require(len(origins) == 1, "unable to locate the verified source CABAC start")
    length = (stages[poc, 2, "mvd"][0] + 7) // 8
    cabac = native[origins[0]:origins[0] + length]
    BASE.require(len(cabac) == length and sha256(cabac[:sealed["cabac_window_byte_count"]]).hexdigest() == sealed["cabac_window_sha256"],
                 "extended CABAC source differs from the verified two-macroblock prefix")
    vector_file = work / "private-p-split-vectors.txt"
    evidence = []
    with vector_file.open("x") as stream:
        for x in range(3):
            frames = {phase: stages[poc, x, phase] for phase in ("skip", "type", "mvd", "cbp", "tx", "qp", "residual", "terminate")}
            BASE.require(frames["skip"][3:5] == (0, 11 if x == 0 else 12) and frames["type"][3:] == (0, x < 2, 2 if x == 2 else 1),
                         "unexpected original P skip or partition type")
            if x < 2:
                bounds = sealed["exact_source_references"][x]["stock_cabac_checkpoints"]
                BASE.require({phase: list(state) for phase, state in frames.items()} == bounds,
                             "first two macroblock checkpoints disagree with the sealed proof")
            commits = contexts[poc, x]
            motion = motions[poc, x, 0, 0]
            mv_x, mv_y = (motion[2] + motion[4], motion[3] + motion[5])
            pred = [pixels[poc, x, "PRED", plane] for plane in range(3)]
            recon = [pixels[poc, x, "RECON", plane] for plane in range(3)]
            BASE.require(b"".join(recon) == stock[x], "instrumented and unmodified FFmpeg reconstruction differ")
            partitions = []
            if x == 2:
                for part in (0, 1):
                    neighbor_x, neighbor_y, pred_x, pred_y, delta_x, delta_y = motions[poc, x, 0, 4*part]
                    resolved_x, resolved_y = resolved[part]
                    phase = resolved_x % 4, resolved_y % 4
                    BASE.require((pred_x + delta_x, pred_y + delta_y) == (resolved_x, resolved_y) and
                                 phase not in {(0, 0), (2, 2)}, "expected the original unsupported quarter-luma phase")
                    partitions.append({"partition": part, "ref_list": 0, "ref_index": 0, "reference_au": 0,
                                       "neighbor_absolute_mvd_sum": [neighbor_x, neighbor_y], "predictor_qpel": [pred_x, pred_y],
                                       "mvd_qpel": [delta_x, delta_y], "resulting_mv_qpel": [resolved_x, resolved_y],
                                       "fractional_luma_phase_qpel": phase})
                BASE.require(tuple(partitions[0]["resulting_mv_qpel"]) == (mv_x, mv_y), "left motion differs")
                verify_fractional_predictions(reference, partitions, pred)
            print(3, raw_type, slice_qp, int.from_bytes(cabac[:2], "big") >> 7, 2 if x == 2 else 0, 1,
                  *frames["type"][:3], *frames["mvd"][:3], mv_x, mv_y,
                  cabac[:8].hex(), b"".join(pred).hex(), len(commits), file=stream)
            for commit in commits:
                print(*commit, file=stream)
            print(length - 8, frames["cbp"][3], frames["tx"][3], *frames["qp"][3:], *offsets[pps], file=stream)
            for phase in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*frames[phase][:3], file=stream)
            print(cabac[8:].hex(), *(matrices[pps][category].hex() for category in (7, 4, 5)), b"".join(recon).hex(), file=stream)
            for block in BASE.block_references(levels[poc, x], poc, frames["cbp"][3]):
                print(*block, file=stream)
            right = partitions[1]["mvd_qpel"] + partitions[1]["resulting_mv_qpel"] if partitions else [0] * 4
            print(x, *motion[4:], *frames["skip"], *right, file=stream)
            evidence.append({"macroblock_x": x, "stock_cabac_checkpoints": frames, "split_partitions": partitions,
                             "stock_mvd_context_commits": commits,
                             "stock_prediction_plane_sha256": [sha256(plane).hexdigest() for plane in pred],
                             "stock_reconstruction_plane_sha256": [sha256(plane).hexdigest() for plane in recon]})
    return vector_file, cabac, evidence


def build(work, verilator, prior_sources):
    previous_entropy, previous_top = BASE.stage_entropy(BASE.SYNTAX / "pb_mb_type_replay_top.sv",
                                                         BASE.MVD / "sony_first_mvd_motion_tb.sv", work)
    previous_driver = BASE.stage_driver(BASE.MOTION / "avc_uhd_inter_first_predict_tb.cpp", work)
    p_entropy, p_top = toprow.stage_entropy(previous_entropy, work), toprow.stage_top(previous_top, work)
    p_tail = toprow.stage_tail(RECON / "avc_cabac_inter_transform8_tail.sv", work)
    p_driver = toprow.stage_driver(previous_driver, work)
    generated = {path.name: path for path in (p_entropy, p_top, p_tail, p_driver)}
    lookup = [NEXT, RECON, BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first",
              BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC]
    references = []
    for name, digest in prior_sources.items():
        paths = [generated[name]] if name in generated else [folder / name for folder in lookup if (folder / name).is_file()]
        BASE.require(len(paths) == 1 and BASE.digest(paths[0]) == digest, f"sealed top-row source differs: {name}")
        references.append(paths[0])
    sources = [stage_entropy(p_entropy, work), stage_top(p_top, work), stage_driver(p_driver, work),
               HERE / "avc_cabac_p_toprow_part_motion.sv"]
    sources.extend(path for path in references if path not in (p_entropy, p_top, p_driver) and path.suffix != ".svh")
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", work / "obj", "--top-module", TOP, f"-I{BASE.row.CABAC}", lint, *sources],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    sources.extend(path for path in references if path.suffix == ".svh")
    return work / "obj" / f"V{TOP}", {path.name: BASE.digest(path) for path in sources}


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
    first, sealed = (json.loads(path.read_text()) for path in (toprow.SEALED, SEALED))
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    BASE.require(BASE.digest(toprow.SEALED) == sealed["sealed_first_reconstruction_receipt_sha256"] and
                 BASE.digest(manifest_path) == first["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == first["native_reference_i420_sha256"] and
                 BASE.digest(args.prefix) == first["stock_oracle"]["native_prefix_sha256"], "expected verified original Sony inputs")
    if args.oracle_work is None:
        args.oracle_work = work / "oracle"
        args.oracle_work.mkdir()
        probe(args.oracle_work, args.ffmpeg_archive, args.prefix)
    oracle_source = json.loads((args.oracle_work / "oracle-source.json").read_text())
    BASE.require(oracle_source["ffmpeg_archive_sha256"] == first["stock_oracle"]["ffmpeg_archive_sha256"] and
                 oracle_source["native_prefix_sha256"] == BASE.digest(args.prefix), "the new oracle source differs")
    stock = stock_macroblocks(args.ffmpeg, args.prefix, manifest)
    fixture, cabac, expected = vectors(work, args.fixture, manifest, args.headers, args.oracle_work / "split-probe.log",
                                     sealed, stock, args.reference)
    executable, compiled = build(work, Path(shutil.which(args.verilator) or args.verilator).absolute(), sealed["compiled_sources_sha256"])
    runs = []
    for gap in (0, 3):
        output = subprocess.check_output([executable, args.reference, fixture, str(gap)], text=True, timeout=40)
        (work / f"gaps-{gap}.log").write_text(output)
        results = []
        for line in output.splitlines():
            au, x, pixels, mvd, reads, clamps, tail, *stalls = map(int, line.split())
            BASE.require(au == 3 and mvd == len(expected[x]["stock_mvd_context_commits"]) and clamps == 0 and
                         (pixels, reads, tail) == {0: (384, 384, 79), 1: (384, 9728, 92), 2: (0, 0, 0)}[x] and
                         (all(stalls) if gap and x < 2 else not any(stalls)), "unexpected replay or stall statistics")
            results.append({"macroblock_x": x, "mvd_context_commits": mvd, "reconstructed_rtl_pixels_matched": pixels,
                            "rtl_reference_fetches": reads, "rtl_header_and_residual_commits": tail,
                            "stall_cycles": dict(zip(("header", "residual_block", "terminate", "reconstruction"), stalls, strict=True))})
        BASE.require([result["macroblock_x"] for result in results] == [0, 1, 2], "expected three consecutive P macroblocks")
        runs.append({"configured_gap_cycles": gap, "macroblocks": results})
    output = work / "sony-p-split-motion.json"
    output.write_text(json.dumps({
        "scope": "Original Sony AU3 macroblocks 0 and 1 through pixels and macroblock 2 through live split motion",
        "physical_hardware": False, "checkpoint_seeded": False, "single_slice_start_per_schedule": True,
        "sealed_toprow_replay_sha256": BASE.digest(SEALED), "stock_oracle": oracle_source,
        "cabac_window_byte_count": len(cabac), "cabac_window_sha256": sha256(cabac).hexdigest(),
        "stock_source_references": expected, "compiled_sources_sha256": compiled, "observations": runs,
        "mb2_independent_software_prediction_samples_matched": 384,
        "next_unsupported_rtl_operation": "8x16 prediction at quarter-luma phases (1,2) and (3,1)",
    }, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
