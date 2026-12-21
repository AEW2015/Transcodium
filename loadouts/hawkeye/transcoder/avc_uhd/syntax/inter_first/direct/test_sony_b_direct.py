#!/usr/bin/env python3
"""Check the original Sony B slice through coded L1 and spatial Direct reconstruction."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
NEXT = HERE.parent / "next"
RECON = HERE.parent / "reconstruct"
sys.path[:0] = [str(NEXT), str(RECON)]
import test_sony_inter_toprow as toprow
from probe_b_direct import probe
from stage_b_direct import TOP, stage_entropy, stage_top
from stage_b_direct_driver import stage as stage_driver


BASE = toprow.base
SEALED = NEXT / "sony-toprow-inter.json"
FIELDS = ("macroblock_x", "direct", "partition_16x16", "spatial_direct", "weighted_bipred_idc", "l0_reference_count",
          "l1_reference_count", "colocated_intra", "uses_l0", "uses_l1", "l0_reference_index", "l1_reference_index",
          "ffmpeg_reference_poc", "mv_x_qpel", "mv_y_qpel", "direct_8x8_inference")


def stock_macroblocks(ffmpeg, prefix, manifest):
    result = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                                      "-f", "h264", "-i", prefix, "-map", "0:v:0", "-vf", "crop=32:16:0:0",
                                      "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1",
                                      "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"], timeout=30)
    display = sorted(range(4), key=lambda au: manifest["packets"][au]["display_index"])
    picture_size = 768
    BASE.require(len(result) == picture_size * len(display), "stock prefix decode returned the wrong frame count")
    begin = picture_size * display.index(1)
    frame = result[begin:begin + picture_size]
    return [b"".join(frame[offset + width*(2*row + column):offset + width*(2*row + column + 1)]
                     for offset, width in ((0, 16), (512, 8), (640, 8)) for row in range(width))
            for column in (0, 1)]


def vectors(work, fixture, manifest, headers, log, stock, recon_seal, toprow_seal):
    stages, levels, contexts, motions, pixels = toprow.read_probe(log)
    resolution = {}
    for raw in re.findall(r"HAWKEYE_B_RESOLVED ([^\n]+)", log.read_text()):
        facts = dict(zip(FIELDS, map(int, raw.split()), strict=True))
        BASE.require(resolution.setdefault(facts["macroblock_x"], facts) == facts, "inconsistent stock Direct reference")
    headers_by_au, qp_base, matrices, offsets = BASE.trace_sources(headers)
    header = headers_by_au[1]
    pps, poc, raw_type = (header[key] for key in ("pic_parameter_set_id", "pic_order_cnt_lsb", "slice_type"))
    slice_qp = qp_base[pps] + header["slice_qp_delta"]
    BASE.require((poc, raw_type, slice_qp) == (30, 6, 23) and header["cabac_init_idc"] == 0 and
                 header["direct_spatial_mv_pred_flag"] == 1 and header["disable_deblocking_filter_idc"] == 1,
                 "expected the original Sony B slice")
    first = next(case for case in recon_seal["exact_source_references"] if case["native_au"] == 1)
    mvd_receipt = json.loads(BASE.MVD_RECEIPT.read_text())
    short_window_hash = next(case["cabac_payload_sha256"] for case in mvd_receipt["independent_context_checkpoints"]
                             if case["native_au"] == 1)
    native = BASE.row.original_nal(fixture, manifest, {"au": 1, "first_mb": 0})
    starts = [i for i in range(56) if sha256(native[i:i + 8]).hexdigest() == short_window_hash]
    BASE.require(len(starts) == 1, "verified eight-byte prefix does not identify the B slice CABAC start")
    length = (stages[poc, 1, "terminate"][0] + 7) // 8
    cabac = native[starts[0]:starts[0] + length]
    BASE.require(len(cabac) == length and sha256(cabac[:first["cabac_aligned_byte_count"]]).hexdigest() == first["cabac_window_sha256"],
                 "the extended CABAC input differs from the verified first B macroblock")
    previous_source_only = toprow_seal["source_observation_only_b_au1_macroblock_1"]
    observed = []
    output = work / "private-b-direct-vectors.txt"
    with output.open("x") as stream:
        for x in (0, 1):
            checkpoints = {phase: stages[poc, x, phase] for phase in ("skip", "type", "mvd", "cbp", "tx", "qp", "residual", "terminate")}
            source = resolution[x]
            inherited_guard = (source["spatial_direct"], source["direct_8x8_inference"], source["weighted_bipred_idc"] == 0,
                               source["l1_reference_count"] == 1, source["colocated_intra"])
            BASE.require(checkpoints["skip"][3:5] == (0, 24 + x) and checkpoints["type"][3] == source["direct"] == x and
                         all(inherited_guard) and source["partition_16x16"] == source["uses_l1"] == 1 and
                         source["uses_l0"] == source["l1_reference_index"] == 0 and (x == 0 or source["l0_reference_index"] == -1) and
                         source["ffmpeg_reference_poc"] == resolution[0]["ffmpeg_reference_poc"] == 65536,
                         "unexpected original B Direct reference or partition mode")
            expected_boundaries = previous_source_only if x else first["stock_cabac_checkpoints"]
            for phase, sealed in expected_boundaries.items():
                BASE.require(list(checkpoints[phase][:len(sealed)]) == sealed, f"verified B macroblock {x} {phase} state differs")
            mv_x, mv_y = source["mv_x_qpel"], source["mv_y_qpel"]
            commits = contexts[poc, x]
            if x == 0:
                ref_list, subblock, _, _, pred_x, pred_y, mvd_x, mvd_y = motions[poc, 0]
                BASE.require((ref_list, subblock, pred_x, pred_y) == (1, 0, 0, 0) and (mvd_x, mvd_y) == (mv_x, mv_y) and
                             len(commits) == 16, "first B macroblock motion differs")
                block_type, direction, cbp_context, type_commits = 2, 2, 81, 4
            else:
                BASE.require((poc, x) not in motions and not commits and checkpoints["mvd"][:3] == checkpoints["type"][:3] and
                             (mv_x, mv_y) == (resolution[0]["mv_x_qpel"], resolution[0]["mv_y_qpel"]),
                             "coded B Direct must inherit motion without MVD bins")
                block_type, direction, cbp_context, type_commits = 0, 4, 78, 2
                mvd_x = mvd_y = 0
            prediction = [pixels[poc, x, "PRED", plane] for plane in range(3)]
            reconstruction = [pixels[poc, x, "RECON", plane] for plane in range(3)]
            BASE.require(b"".join(reconstruction) == stock[x] and [len(plane) for plane in prediction] == [256, 64, 64],
                         "instrumented B pixels differ from the unmodified FFmpeg decode")
            print(1, raw_type, slice_qp, int.from_bytes(cabac[:2], "big") >> 7, block_type, direction,
                  *checkpoints["type"][:3], *checkpoints["mvd"][:3], mv_x, mv_y,
                  cabac[:8].hex(), b"".join(prediction).hex(), len(commits), file=stream)
            for commit in commits:
                print(*commit, file=stream)
            print(length - 8, checkpoints["cbp"][3], checkpoints["tx"][3], *checkpoints["qp"][3:], *offsets[pps], file=stream)
            for phase in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*checkpoints[phase][:3], file=stream)
            print(cabac[8:].hex(), *(matrices[pps][category].hex() for category in (7, 4, 5)),
                  b"".join(reconstruction).hex(), file=stream)
            blocks = BASE.block_references(levels[poc, x], poc, checkpoints["cbp"][3])
            for block in blocks:
                print(*block, file=stream)
            print(x, mvd_x, mvd_y, *checkpoints["skip"], cbp_context, type_commits, *map(int, inherited_guard), file=stream)
            observed.append({"stock_resolved_motion": source, "stock_cabac_checkpoints": checkpoints,
                             "stock_mvd_context_commits": commits, "stock_nonzero_levels": sum(block[1].bit_count() for block in blocks),
                             "stock_prediction_plane_sha256": [sha256(plane).hexdigest() for plane in prediction],
                             "stock_reconstruction_plane_sha256": [sha256(plane).hexdigest() for plane in reconstruction]})
    return output, observed, cabac


def build(work, verilator, top_sources):
    entropy, outer = BASE.stage_entropy(BASE.SYNTAX / "pb_mb_type_replay_top.sv",
                                        BASE.MVD / "sony_first_mvd_motion_tb.sv", work)
    driver = BASE.stage_driver(BASE.MOTION / "avc_uhd_inter_first_predict_tb.cpp", work)
    p_entropy, p_top = toprow.stage_entropy(entropy, work), toprow.stage_top(outer, work)
    p_tail = toprow.stage_tail(RECON / "avc_cabac_inter_transform8_tail.sv", work)
    p_driver = toprow.stage_driver(driver, work)
    generated = {path.name: path for path in (p_entropy, p_top, p_tail, p_driver)}
    lookup = [NEXT, RECON, BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first",
              BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC]
    references = []
    for name, expected in top_sources.items():
        paths = [generated[name]] if name in generated else [folder / name for folder in lookup if (folder / name).is_file()]
        BASE.require(len(paths) == 1 and BASE.digest(paths[0]) == expected, f"sealed top-row RTL differs: {name}")
        references.append(paths[0])
    sources = [stage_entropy(p_entropy, work), stage_top(p_top, work), stage_driver(p_driver, work),
               HERE / "avc_uhd_b_spatial_direct_l1.sv"]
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
    first, p = (json.loads(path.read_text()) for path in (toprow.SEALED, SEALED))
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    BASE.require(BASE.digest(toprow.SEALED) == p["sealed_first_reconstruction_receipt_sha256"] and
                 BASE.digest(manifest_path) == first["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == first["native_reference_i420_sha256"] and
                 BASE.digest(args.prefix) == first["stock_oracle"]["native_prefix_sha256"], "expected verified original source inputs")
    stock = stock_macroblocks(args.ffmpeg, args.prefix, manifest)
    if args.oracle_work is None:
        args.oracle_work = work / "oracle"
        args.oracle_work.mkdir()
        probe(args.oracle_work, args.ffmpeg_archive, args.prefix)
    oracle_source = json.loads((args.oracle_work / "oracle-source.json").read_text())
    BASE.require(oracle_source["ffmpeg_archive_sha256"] == first["stock_oracle"]["ffmpeg_archive_sha256"] and
                 oracle_source["native_prefix_sha256"] == BASE.digest(args.prefix), "Direct oracle is unpinned")
    fixture, expected, cabac = vectors(work, args.fixture, manifest, args.headers, args.oracle_work / "direct-probe.log", stock, first, p)
    executable, compiled = build(work, Path(shutil.which(args.verilator) or args.verilator).absolute(), p["compiled_sources_sha256"])
    runs = []
    for gap in (0, 3):
        output = subprocess.check_output([executable, args.reference, fixture, str(gap)], text=True, timeout=40)
        (work / f"gaps-{gap}.log").write_text(output)
        results = []
        for line in output.splitlines():
            au, x, pixels, mvd_commits, reads, clamps, tail_commits, *stalls = map(int, line.split())
            BASE.require((au, pixels, mvd_commits, reads, clamps) == (1, 384, 16 if x == 0 else 0, 9728, 992) and
                         (all(stalls) if gap else not any(stalls)), "expected uninterrupted original B macroblock results")
            results.append({"macroblock_x": x, "prediction_pixels_matched": pixels, "reconstruction_pixels_matched": pixels,
                            "residual_blocks_matched": 14, "reference_fetches": reads, "clamped_reference_fetches": clamps,
                            "mvd_context_commits": mvd_commits, "residual_and_header_context_commits": tail_commits,
                            "stall_cycles": dict(zip(("header", "residual_block", "terminate", "reconstruction"), stalls, strict=True))})
        BASE.require([result["macroblock_x"] for result in results] == [0, 1], "expected two consecutive B macroblocks")
        runs.append({"configured_gap_cycles": gap, "macroblocks": results})
    output = work / "sony-b-spatial-direct.json"
    output.write_text(json.dumps({
        "scope": "Two consecutive original Sony B macroblocks through live CABAC and reconstruction",
        "native_au": 1, "physical_hardware": False, "single_slice_start_per_schedule": True, "checkpoint_seeded": False,
        "sealed_toprow_replay_sha256": BASE.digest(SEALED), "stock_oracle": oracle_source,
        "cabac_window_byte_count": len(cabac), "cabac_window_sha256": sha256(cabac).hexdigest(),
        "b_direct_inherits_retained_l1_reference_under_changed_input_handle": True,
        "exact_source_references": expected, "compiled_sources_sha256": compiled, "observations": runs,
    }, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
