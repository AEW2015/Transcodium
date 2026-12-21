#!/usr/bin/env python3
"""Replay complete luma macroblocks at the original Sony Intra16 slice starts."""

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

from test_original_i16_ac import REFERENCE, TABLE, decode_ac, extend_tail, reference_decoder
from test_original_i16_dc import (CABAC, EXPECTED, HERE, SCAN_TO_RASTER, SONY_SHA256, digest, load_rows,
                                  require, stage_arithmetic)

sys.path.insert(0, str(HERE.parent))

from scaling.verify_scaling_lists import expected_from_trace
from test_i16_first_luma import WIDTH, software_pixels
from test_reconstruct_block import pack


TOP = "original_i16_luma_tb"
BLOCK_COORDINATES = tuple((x, y) for group_y in (0, 2) for group_x in (0, 2)
                          for y in (group_y, group_y + 1) for x in (group_x, group_x + 1))


def raster(values, scan):
    result = [0] * 16
    for index, value in zip(scan, values, strict=True):
        result[index] = value
    return result


def luma_reference(row, tuples, arithmetic):
    first_bit, trace, decode, bypass = reference_decoder(row, tuples, arithmetic)
    return first_bit, decode_luma_ac(trace, decode, bypass)


def decode_luma_ac(trace, decode, bypass):
    coded = {}
    output = []
    for x, y in BLOCK_COORDINATES:
        # Slice start: the two macroblock edges are unavailable. Internal blocks
        # inherit the coded state of their earlier top and left 4x4 neighbors.
        cbf_context = 89 + coded.get((x - 1, y), 1) + 2 * coded.get((x, y - 1), 1)
        cbf, mask, _, _, end, levels = decode_ac(trace, decode, bypass, cbf_context)
        coded[x, y] = cbf
        output.append((cbf_context, cbf, mask, end, raster(levels[:15], SCAN_TO_RASTER[1:])))
    return output


def build(work, verilator, chroma=False, macroblock=False):
    arithmetic = work / "avc_cabac_bin_decoder.sv"
    stage_arithmetic(arithmetic)
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(HERE.parents[2] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    top = "original_i16_macroblock_tb" if macroblock else "original_i16_chroma_tb" if chroma else TOP
    sources = [arithmetic, CABAC / "avc_cabac_context_rom.sv", CABAC / "avc_cabac_context_init.sv",
               HERE / "avc_cabac_i16_dc_level.sv", HERE.parent / "avc_uhd_dc_transform.sv",
               HERE.parent / "avc_uhd_inverse_scale.sv", HERE.parent / "avc_uhd_reconstruct_block.sv",
               HERE / "original_cabac_seed_backend.sv", HERE / f"{top}.sv", HERE / f"{TOP}.cpp"]
    if chroma or macroblock:
        sources += [HERE / "avc_cabac_chroma420_residual.sv", HERE.parent / "avc_uhd_i16_chroma_reconstruct.sv"]
    if not chroma:
        sources += [HERE / "avc_cabac_i16_dc_map.sv", HERE / "avc_cabac_i16_ac_map.sv", HERE / "avc_cabac_i16_luma_ac.sv",
                    HERE.parent / "avc_uhd_i16_luma_reconstruct.sv"]
    if macroblock:
        sources += [HERE / "avc_cabac_i16_luma_dc.sv", HERE / "avc_cabac_i16_macroblock420.sv"]
    cppflags = ["-CFLAGS", "-DSONY_MACROBLOCK"] if macroblock else ["-CFLAGS", "-DSONY_CHROMA"] if chroma else []
    with (work / "build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "2",
                        "--Mdir", work / "obj", "--top-module", top, f"-I{CABAC}", *cppflags, lint, *sources],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=180)
    return work / "obj" / f"V{top}", {path.name: digest(path) for path in sources}


def original_vectors(args, work, manifest, stats):
    sealed_dc = json.loads(EXPECTED.read_text())
    require(digest(args.seams) == sealed_dc["original_seams_sha256"] and
            digest(args.oracle) == sealed_dc["independent_oracle_sha256"], "original post-DC fixture differs")
    rows = load_rows(args.seams, args.oracle)
    pps_rows = json.loads(args.pps.read_text())["blocks"]
    weight_lists = expected_from_trace(args.headers)
    require(manifest["source_sha256"] == SONY_SHA256 == digest(args.clip), "expected original camera source")
    tuples = [int(value, 16) for value in re.findall(r"17'h([0-9a-f]{5})", TABLE.read_text())]
    arithmetic = runpy.run_path(str(REFERENCE))
    pixels = software_pixels(args.clip, args.ffmpeg, work / "ffmpeg.log", width=16, skip_deblock=True)
    pixel_digest = sha256()
    context_counts = Counter()
    vectors = work / "private-vectors.txt"
    with vectors.open("x") as output:
        for index, (row, pps_row) in enumerate(zip(rows, pps_rows, strict=True)):
            au, first_mb = row["au"], row["first_mb"]
            require((au, first_mb, row["mb_qpy"], row["i16_dc_levels_scan"]) ==
                    (pps_row["au"], pps_row["first_mb"], pps_row["mb_qpy"], pps_row["levels_scan"]),
                    f"DC/PPS mismatch at slice {index}")
            require(row["cbp_luma"] == 15 and first_mb % (WIDTH // 16) == 0,
                    "expected luma AC in every quadrant of the original row-aligned slice")
            pts = manifest["packets"][au]["pts"]
            expected = pixels[pts][first_mb // (WIDTH // 16)]
            pixel_digest.update(expected)
            row = extend_tail(row, args.fixture, manifest, span=512)
            first_bit, blocks = luma_reference(row, tuples, arithmetic)
            weights = sorted((item[2], item[3]) for item in weight_lists[pps_row["pps_id"]][2] if item[0] == 0)
            require([position for position, _ in weights] == list(range(16)), "missing raster luma weights")
            print(index, row["levels_cod_range"], row["levels_cod_offset"], row["slice_qpy"], row["mb_qpy"], first_bit,
                  pack([weight for _, weight in weights], 8), pack(raster(row["i16_dc_levels_scan"], SCAN_TO_RASTER), 16),
                  row["tail_hex"], file=output)
            for (x, y), (context, coded, mask, end, levels) in zip(BLOCK_COORDINATES, blocks, strict=True):
                patch = [expected[16 * py + px] for py in range(4 * y, 4 * y + 4) for px in range(4 * x, 4 * x + 4)]
                print(coded, mask, *end, pack(levels, 16), pack(patch, 8), file=output)
                context_counts[context] += 1
                stats["coded_4x4"] += coded
                stats["signed_ac_levels"] += mask.bit_count()
            stats["ac_source_bits_consumed"] += blocks[-1][3][0]
    stats["cabac_cbf_context_counts"] = dict(sorted(context_counts.items()))
    stats["stock_i_pictures"] = len(pixels)
    stats["stock_predeblock_luma_sha256"] = pixel_digest.hexdigest()
    return vectors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="new private output directory")
    parser.add_argument("clip", type=Path, help="the original Sony MP4")
    parser.add_argument("fixture", type=Path, help="original Annex B fixture and packet manifest directory")
    parser.add_argument("seams", type=Path, help="original Sony post-QP seams")
    parser.add_argument("oracle", type=Path, help="the DC replay's original post-DC oracle")
    parser.add_argument("pps", type=Path, help="normalized-levels-with-pps.json from the DC replay")
    parser.add_argument("headers", type=Path, help="FFmpeg trace_headers from the original Sony clip")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    manifest_file = args.fixture / "packet_manifest.json"
    stats = Counter()
    vectors = original_vectors(args, work, json.loads(manifest_file.read_text()), stats)
    executable, sources = build(work, verilator)
    observations = []
    for stalls in (0, 3):
        line = subprocess.check_output([executable, vectors, str(stalls)], text=True, timeout=60)
        (work / f"stalls-{stalls}.log").write_text(line)
        mb, blocks, pixels, shortest, longest = map(int, line.split())
        require((mb, blocks, pixels) == (143, 2288, 36608), "incomplete original luma reconstruction")
        observations.append({"stalls": stalls, "matched_luma_macroblocks": mb, "matched_luma_4x4": blocks,
                             "matched_luma_pixels": pixels,
                             "minimum_model_cycles_per_macroblock": shortest, "maximum_model_cycles_per_macroblock": longest})
    receipt = {"scope": "All sixteen luma blocks of the original Sony Intra16 slice-start macroblocks",
               "physical_hardware": False, "arithmetic_seeded_at_post_dc": True,
               "source_sha256": SONY_SHA256, "packet_manifest_sha256": digest(manifest_file),
               "post_dc_oracle_sha256": digest(args.oracle), "pps_checkpoints_sha256": digest(args.pps),
               "ffmpeg_sha256": digest(Path(shutil.which(args.ffmpeg) or args.ffmpeg)),
               "compiled_sources_sha256": sources, **stats, "observations": observations}
    result = work / "original-i16-luma.json"
    result.write_text(json.dumps(receipt, indent=2) + "\n")
    print(result)


if __name__ == "__main__":
    main()
