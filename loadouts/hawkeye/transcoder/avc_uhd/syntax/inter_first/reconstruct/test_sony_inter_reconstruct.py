#!/usr/bin/env python3
"""Check the first native Sony P/B inter macroblocks against stock FFmpeg."""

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
AVC = HERE.parents[2]
SYNTAX = AVC / "syntax"
MVD = INTER / "mvd"
MOTION = INTER / "motion"
sys.path[:0] = [str(MVD), str(INTER), str(AVC), str(AVC / "residual")]
from test_sony_live_mvd import row
from probe_inter_residual import SOURCE_ARCHIVE_SHA256, command, probe
from scaling.verify_scaling_lists import expected_from_trace, zigzag
from stage_inter_driver import stage as stage_driver
from stage_inter_tail import stage as stage_entropy
from test_original_i16_chroma import pps_offsets


TOP = "sony_first_inter_tail_tb"
ORACLE = INTER / "sony-first-inter.json"
MVD_RECEIPT = MVD / "sony-live-mvd-motion.json"
require, digest = row.require, row.digest


def observed(log):
    stages, levels, pixels = {}, {}, {}
    for kind, raw in re.findall(r"HAWKEYE_INTER_(CABAC|LEVEL|PRED|RECON) ([^\n]+)", log.read_text()):
        poc, *fields = raw.split()
        if kind == "CABAC":
            phase, *values = fields
            target, key, value = stages, (int(poc), phase), tuple(map(int, values))
        elif kind == "LEVEL":
            category, block, scan, value = map(int, fields)
            target, key = levels, (int(poc), category, block, scan)
        else:
            plane, hex_pixels = fields
            target, key, value = pixels, (kind, int(poc), int(plane)), bytes.fromhex(hex_pixels)
        require(target.setdefault(key, value) == value, f"inconsistent FFmpeg oracle observation for {key}")
    return stages, levels, pixels


def trace_sources(headers):
    trace = headers.read_text()
    packets = re.split(r"(?m)^\[trace_headers @ [^\]]+\] Packet: \d+ bytes[^\n]*\n", trace)[1:]
    source = {}
    for au in (1, 3):
        body = re.split(r"\[trace_headers @ [^\]]+\] Slice Header\n", packets[au])[1]
        fields = dict((name, int(value)) for name, value in re.findall(r"\s(\w+)\s+[01]+ = (-?\d+)", body))
        # Only the first header is relevant. Later VCL headers have their own trace sections.
        source[au] = fields
    qp_base = {}
    for body in re.split(r"\] Picture Parameter Set\n", trace)[1:]:
        pps, delta = (int(re.search(rf"\s{key}\s+[01]+ = (-?\d+)", body)[1])
                      for key in ("pic_parameter_set_id", "pic_init_qp_minus26"))
        require(qp_base.setdefault(pps, 26 + delta) == 26 + delta, "PPS initial QP changed")
    matrices = defaultdict(dict)
    for pps, (_, _, entries) in expected_from_trace(headers).items():
        for category, count in ((7, 64), (4, 16), (5, 16)):
            raster = sorted((position, weight) for matrix, _, position, weight in entries if matrix == category)
            require([position for position, _ in raster] == list(range(count)), "missing inter scaling matrix")
            matrices[pps][category] = bytes(weight for _, weight in raster)
    return source, qp_base, matrices, pps_offsets(headers)


def block_references(levels, poc, cbp):
    levels_by_block = [[0] * 64 for _ in range(14)]
    masks = [0] * 14
    zigzag4, zigzag8 = zigzag(4), zigzag(8)
    for (frame, category, offset, scan), level in levels.items():
        if frame != poc:
            continue
        if category == 5:
            require(offset in (0, 4, 8, 12), "unexpected FFmpeg luma block index")
            block, raster = offset // 4, zigzag8[scan]
        elif category == 3:
            require(offset in (49, 50), "unexpected FFmpeg chroma DC block index")
            block, raster = offset - 45, scan
        else:
            require(category == 4 and offset // 16 in (1, 2) and offset % 16 < 4,
                    "unexpected FFmpeg chroma AC block index")
            block, raster = 6 + 4 * (offset // 16 - 1) + offset % 16, zigzag4[scan + 1]
        masks[block] |= 1 << scan
        levels_by_block[block][raster] = level
    return [(int(bool(cbp & (1 << i))) if i < 4 else int(bool(mask)), mask, *coefficients)
            for i, (mask, coefficients) in enumerate(zip(masks, levels_by_block, strict=True))]


def stock_pixels(ffmpeg, prefix, manifest):
    output = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                                      "-f", "h264", "-i", prefix, "-map", "0:v:0", "-vf", "crop=16:16:0:0",
                                      "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1",
                                      "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"], timeout=30)
    display = sorted(range(4), key=lambda au: manifest["packets"][au]["display_index"])
    require(len(output) == 384 * len(display), "stock decoder emitted unexpected prefix pictures")
    return {au: output[384 * index:384 * (index + 1)] for index, au in enumerate(display)}


def vectors(work, fixture, manifest, headers, log, oracle, mvd, stock_decoded_pixels):
    stages, levels, pixels = observed(log)
    headers_by_au, qp_base, matrices, offsets = trace_sources(headers)
    output = work / "private-inter-vectors.txt"
    references = []
    with output.open("x") as stream:
        for stock, mvd_case in zip(oracle["cases"], mvd["independent_context_checkpoints"], strict=True):
            au = stock["native_access_unit"]
            require(mvd_case["native_au"] == au, "sealed context data has a different access unit")
            header = headers_by_au[au]
            require(header["first_mb_in_slice"] == 0 and header["cabac_init_idc"] == 0 and
                    header["disable_deblocking_filter_idc"] == 1, "unexpected original inter slice features")
            pps, poc = (header[key] for key in ("pic_parameter_set_id", "pic_order_cnt_lsb"))
            slice_qp = qp_base[pps] + header["slice_qp_delta"]
            checkpoints = {name: stages[poc, name] for name in ("mvd", "cbp", "tx", "qp", "residual", "terminate")}
            require(list(checkpoints["mvd"]) == stock["actual_post_mvd_bits_range_offset"] and
                    checkpoints["cbp"][3] == stock["coded_pattern"] and checkpoints["tx"][3] == 1 and
                    checkpoints["qp"][3] == stock["qp"] == slice_qp + checkpoints["qp"][4] and
                    checkpoints["terminate"][3] == 0, "stock boundary disagrees with prior native source validation")
            native = row.original_nal(fixture, manifest, {"au": au, "first_mb": 0})
            starts = [i for i in range(56) if sha256(native[i:i+8]).hexdigest() == mvd_case["cabac_payload_sha256"]]
            require(len(starts) == 1, "sealed eight-byte window does not identify one original CABAC start")
            length = (checkpoints["terminate"][0] + 7) // 8
            cabac = native[starts[0]:starts[0] + length]
            require(len(cabac) == length and length > 8, "incomplete native continuation")
            predicted = [pixels["PRED", stock["poc"], plane] for plane in range(3)]
            reconstructed = [pixels["RECON", poc, plane] for plane in range(3)]
            require(b"".join(reconstructed) == stock_decoded_pixels[au],
                    "unmodified FFmpeg reconstructed different pixels from the instrumented oracle")
            for plane in range(3):
                sealed = stock["predicted_planes"][plane]
                require(len(reconstructed[plane]) == sealed["matched_samples"] and
                        sha256(predicted[plane]).hexdigest() == sealed["sample_sha256"], "stock motion oracle differs")
            commits = mvd_case["committed_mvd_contexts"]
            print(au, header["slice_type"], slice_qp, int.from_bytes(cabac[:2], "big") >> 7, stock["normalized_mb_type"],
                  stock["ref_list"] + 1, *stock["previously_verified_post_type_bits_range_offset"], *checkpoints["mvd"],
                  stock["mv_x_qpel"], stock["mv_y_qpel"], cabac[:8].hex(), b"".join(predicted).hex(), len(commits), file=stream)
            for commit in commits:
                print(*commit, file=stream)
            print(length - 8, checkpoints["cbp"][3], checkpoints["tx"][3], *checkpoints["qp"][3:], *offsets[pps], file=stream)
            for name in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*checkpoints[name][:3], file=stream)
            print(cabac[8:].hex(), *(matrices[pps][category].hex() for category in (7, 4, 5)),
                  b"".join(reconstructed).hex(), file=stream)
            blocks = block_references(levels, poc, checkpoints["cbp"][3])
            for block in blocks:
                print(*block, file=stream)
            references.append({
                "native_au": au, "source_pts": manifest["packets"][au]["pts"], "slice_type": stock["slice_type"],
                "picture_order_count": stock["poc"], "slice_pps": pps, "slice_qp": slice_qp,
                "cabac_aligned_byte_count": length, "cabac_window_sha256": sha256(cabac).hexdigest(),
                "stock_cabac_checkpoints": checkpoints, "stock_nonzero_levels": sum(block[1].bit_count() for block in blocks),
                "stock_reconstructed_planes_sha256": [sha256(value).hexdigest() for value in reconstructed],
                "stock_reconstructed_samples_differing_from_prediction": sum(
                    a != b for a, b in zip(b"".join(predicted), b"".join(reconstructed), strict=True)),
            })
    return output, references


def build(work, verilator):
    receipt = json.loads(MVD_RECEIPT.read_text())["compiled_sources_sha256"]
    for path in (MVD / "avc_cabac_mvd.sv", MVD / "sony_first_mvd_motion_tb.sv", MOTION / "avc_uhd_inter_first_predict.sv"):
        require(digest(path) == receipt[path.name], f"sealed motion source differs: {path.name}")
    entropy, top = stage_entropy(SYNTAX / "pb_mb_type_replay_top.sv", MVD / "sony_first_mvd_motion_tb.sv", work)
    driver = stage_driver(MOTION / "avc_uhd_inter_first_predict_tb.cpp", work)
    sources = [entropy, top, driver, MVD / "avc_cabac_mvd.sv", SYNTAX / "native_first/avc_cabac_residual_context.sv",
               MOTION / "avc_uhd_inter_first_predict.sv", HERE / "avc_cabac_inter_cbp_qp.sv",
               HERE / "avc_cabac_inter_transform8_tail.sv", HERE / "avc_uhd_inter_transform8_reconstruct.sv"]
    sources += [SYNTAX / f"avc_cabac_{name}.sv" for name in ("mb_skip", "pb_mb_type", "sub_mb_type")]
    sources += [row.CABAC / f"avc_cabac_{name}.sv" for name in ("slice_feeder", "bin_decoder", "context_init", "context_rom")]
    sources += [AVC / "residual" / f"avc_cabac_{name}.sv" for name in ("luma8_residual", "chroma420_residual", "i8_macroblock420", "i16_dc_level")]
    sources += [AVC / f"avc_uhd_{name}.sv" for name in ("dc_transform", "i16_chroma_reconstruct", "inverse_scale", "reconstruct_block")]
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", work / "obj", "--top-module", TOP, f"-I{row.CABAC}", lint, *sources],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    includes = [row.CABAC / name for name in ("avc_cabac_tables.svh", "avc_cabac_context_420_table.svh")]
    return work / "obj" / f"V{TOP}", {path.name: digest(path) for path in sources + includes}


def reference_picture(args, work, manifest, expected):
    if args.reference is not None:
        picture = args.reference
        provenance = "provided byte-identical prior native RTL or stock surface"
    else:
        packet = manifest["packets"][0]
        au_file = work / "private-native-au0.h264"
        with (args.fixture / manifest["payload_filename"]).open("rb") as stream:
            stream.seek(packet["annexb_offset"])
            data = stream.read(packet["annexb_bytes"])
        require(sha256(data).hexdigest() == packet["annexb_sha256"], "original IDR access unit differs")
        au_file.write_bytes(data)
        picture = work / "private-au0-reference.i420"
        command([args.ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-threads", "1", "-f", "h264", "-i", au_file,
                 "-frames:v", "1", "-pix_fmt", "yuv420p", "-f", "rawvideo", picture], work, work / "reference.log")
        provenance = "regenerated stock AU0 surface verified byte-identical to previously reconstructed native RTL AU0"
    require(digest(picture) == expected, "reference differs from the previously verified native RTL picture")
    return picture, provenance


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    oracle_input = parser.add_mutually_exclusive_group(required=True)
    oracle_input.add_argument("--oracle-work", type=lambda value: Path(value).resolve())
    oracle_input.add_argument("--ffmpeg-archive", type=lambda value: Path(value).resolve())
    parser.add_argument("--reference", type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work
    work.mkdir(mode=0o700, parents=True)
    oracle, mvd = (json.loads(path.read_text()) for path in (ORACLE, MVD_RECEIPT))
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    require(digest(manifest_path) == mvd["packet_manifest_sha256"] and digest(ORACLE) == mvd["stock_source_oracle_sha256"],
            "expected sealed original Sony source and motion metadata")
    if args.oracle_work is None:
        args.oracle_work = work / "oracle"
        args.oracle_work.mkdir()
        probe(args.ffmpeg_archive, args.fixture, args.oracle_work, 2)
    stock_source = json.loads((args.oracle_work / "oracle-source.json").read_text())
    prefix = args.oracle_work / "initial-native-access-units.h264"
    require(stock_source["ffmpeg_archive_sha256"] == SOURCE_ARCHIVE_SHA256 and
            digest(prefix) == stock_source["native_prefix_sha256"] == oracle["native_source_prefix_sha256"],
            "stock probe source differs")
    frame, provenance = reference_picture(args, work, manifest, mvd["native_reference_i420_sha256"])
    samples, references = vectors(work, args.fixture, manifest, args.headers,
                                  args.oracle_work / "inter-residual-probe.log", oracle, mvd,
                                  stock_pixels(args.ffmpeg, prefix, manifest))
    executable, compiled = build(work, Path(shutil.which(args.verilator) or args.verilator).absolute())
    results = []
    for gap in (0, 3):
        output = subprocess.check_output([executable, frame, samples, str(gap)], text=True, timeout=40)
        (work / f"gaps-{gap}.log").write_text(output)
        cases = []
        for line in output.splitlines():
            au, pixels, mvd_commits, reads, clamps, tail_commits, *stalls = map(int, line.split())
            expected = {1: (384, 16, 9728, 992, 78), 3: (384, 2, 384, 0, 79)}
            require((pixels, mvd_commits, reads, clamps, tail_commits) == expected[au] and
                    (all(stalls) if gap else not any(stalls)), "incomplete integration or stall check")
            cases.append({"native_au": au, "prediction_pixels_matched": pixels, "reconstructed_pixels_matched": pixels,
                          "reference_fetches": reads, "clamped_fetches": clamps, "mvd_context_commits": mvd_commits,
                          "inter_tail_context_commits": tail_commits, "residual_blocks_matched": 14,
                          "stall_cycles": dict(zip(("header", "residual_block", "terminate", "reconstruction"), stalls, strict=True))})
        require([case["native_au"] for case in cases] == [1, 3], "missing an original inter macroblock")
        results.append({"configured_gap_cycles": gap, "cases": cases})
    output = work / "sony-native-inter-reconstruction.json"
    output.write_text(json.dumps({
        "scope": "Sony original first B and P macroblocks through live CABAC, motion prediction and RTL reconstruction",
        "physical_hardware": False, "entropy_checkpoint_seeded": False, "first_macroblock": 0,
        "original_source_sha256": oracle["original_source_sha256"], "packet_manifest_sha256": digest(manifest_path),
        "original_motion_proof_sha256": digest(MVD_RECEIPT), "stock_oracle": stock_source,
        "all_reconstructed_samples_also_match_unmodified_ffmpeg": True,
        "native_reference_i420_sha256": digest(frame), "native_reference_provenance": provenance,
        "compiled_sources_sha256": compiled, "exact_source_references": references, "observations": results,
    }, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
