#!/usr/bin/env python3
"""Check continuous original CABAC through all residuals and pixels of one Intra16 macroblock."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess

from test_original_i16_ac import REFERENCE, TABLE, decode_ac, extend_tail, reference_decoder
from test_original_i16_chroma import chroma_qp, decode_chroma, pps_offsets
from test_original_i16_dc import EXPECTED, SCAN_TO_RASTER, SONY_SHA256, digest, load_rows, require
from test_original_i16_luma import BLOCK_COORDINATES, build, decode_luma_ac, raster
from scaling.verify_scaling_lists import expected_from_trace
from test_i16_first_luma import HEIGHT, WIDTH, software_frame_strips
from test_reconstruct_block import pack


def source_vectors(args, work, manifest):
    require(manifest["source_sha256"] == SONY_SHA256 == digest(args.clip), "expected original camera source")
    sealed = json.loads(EXPECTED.read_text())
    require(digest(args.seams) == sealed["original_seams_sha256"] and digest(args.oracle) == sealed["independent_oracle_sha256"],
            "original post-DC fixture differs")
    rows = load_rows(args.seams, args.oracle)
    pps = json.loads(args.pps.read_text())["blocks"]
    rom = [int(value, 16) for value in re.findall(r"17'h([0-9a-f]{5})", TABLE.read_text())]
    arithmetic = runpy.run_path(str(REFERENCE))
    offsets = pps_offsets(args.headers)
    matrices = expected_from_trace(args.headers)
    strips = software_frame_strips(args.clip, args.ffmpeg, work / "ffmpeg.log", width=16, skip_deblock=True)
    vectors = work / "private-vectors.txt"
    total_bits = 0
    pixel_hash = sha256()
    with vectors.open("x") as output:
        for index, (row, pps_row) in enumerate(zip(rows, pps, strict=True)):
            au, mb, qpy = row["au"], row["first_mb"], row["mb_qpy"]
            require((au, mb, qpy) == (pps_row["au"], pps_row["first_mb"], pps_row["mb_qpy"]) and
                    mb % (WIDTH // 16) == 0 and row["cbp_luma"] == 15, f"unexpected slice {index}")
            pps_id = pps_row["pps_id"]
            weights = [[weight for _, weight in sorted((pos, weight) for category, _, pos, weight in matrices[pps_id][2]
                                                        if category == plane)] for plane in range(3)]
            cb_qp, cr_qp = (chroma_qp(qpy, offset) for offset in offsets[pps_id])
            row = extend_tail(row, args.fixture, manifest, span=512)
            first_bit, trace, decide, bypass = reference_decoder(row, rom, arithmetic, post_qp=True)
            coded, mask, _, _, end, dc = decode_ac(trace, decide, bypass, 88, (105, 166, 227, 16))
            require(dc == row["i16_dc_levels_scan"] and end == (row["levels_bits"], row["levels_cod_range"], row["levels_cod_offset"]),
                    f"independent continuous luma DC diverged at slice {index}")
            dc = raster(dc, SCAN_TO_RASTER)
            luma = decode_luma_ac(trace, decide, bypass)
            chroma = decode_chroma(trace, decide, bypass, row["cbp_chroma"])
            print(index, row["cod_range"], row["cod_offset"], row["slice_qpy"], row["cbp_chroma"], first_bit,
                  qpy, cb_qp, cr_qp, *(pack(weight, 8) for weight in weights), row["tail_hex"], file=output)
            print(coded, mask, *end, pack(dc, 16), pack(bytes(16), 8), file=output)
            strip = strips[manifest["packets"][au]["pts"]]
            mb_y = mb // (WIDTH // 16)
            for (x, y), (_, coded, mask, end, levels) in zip(BLOCK_COORDINATES, luma, strict=True):
                pos = mb_y * 256 + y * 64 + x * 4
                block = bytes(strip[pos + row * 16 + col] for row in range(4) for col in range(4))
                pixel_hash.update(block)
                print(coded, mask, *end, pack(levels, 16), pack(block, 8), file=output)
            for slot, (coded, mask, end, levels) in enumerate(chroma):
                block = bytes(16)
                if slot >= 2:
                    plane, index = divmod(slot - 2, 4)
                    y, x = divmod(index, 2)
                    pos = 16 * HEIGHT + plane * 4 * HEIGHT + mb_y * 64 + y * 32 + x * 4
                    block = bytes(strip[pos + row * 8 + col] for row in range(4) for col in range(4))
                    pixel_hash.update(block)
                print(coded, mask, *end, pack(levels, 16), pack(block, 8), file=output)
            total_bits += chroma[-1][2][0]
    return vectors, total_bits, pixel_hash.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="new private output directory")
    parser.add_argument("clip", type=Path, help="original Sony MP4")
    parser.add_argument("fixture", type=Path, help="original Annex B source fixture")
    parser.add_argument("seams", type=Path, help="original post-QP seams")
    parser.add_argument("oracle", type=Path, help="original post-DC oracle")
    parser.add_argument("pps", type=Path, help="normalized-levels-with-pps.json")
    parser.add_argument("headers", type=Path, help="original FFmpeg trace_headers output")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    manifest_file = args.fixture / "packet_manifest.json"
    vectors, bits, pixels = source_vectors(args, work, json.loads(manifest_file.read_text()))
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    executable, sources = build(work, verilator, macroblock=True)
    observations = []
    for stalls in (0, 3):
        line = subprocess.check_output([executable, vectors, str(stalls)], text=True, timeout=60)
        (work / f"stalls-{stalls}.log").write_text(line)
        mb, blocks, matched, shortest, longest = map(int, line.split())
        require((mb, blocks, matched) == (143, 3861, 54912), "incomplete original macroblock reconstruction")
        observations.append({"stalls": stalls, "matched_macroblocks": mb, "matched_residual_blocks": blocks,
                             "matched_420_pixels": matched, "minimum_model_cycles_per_macroblock": shortest,
                             "maximum_model_cycles_per_macroblock": longest})
    receipt = {"scope": "Original Sony Intra16 4:2:0 macroblocks, continuous post-QP CABAC through luma and chroma",
               "physical_hardware": False, "arithmetic_seeded_at_post_qp": True, "chrominance_reseeded": False,
               "source_sha256": SONY_SHA256, "packet_manifest_sha256": digest(manifest_file),
               "post_qp_seams_sha256": digest(args.seams), "post_dc_oracle_sha256": digest(args.oracle),
               "pps_checkpoints_sha256": digest(args.pps), "ffmpeg_sha256": digest(Path(shutil.which(args.ffmpeg) or args.ffmpeg)),
               "compiled_sources_sha256": sources, "stock_predeblock_ycbcr_sha256": pixels,
               "residual_source_bits_consumed": bits, "observations": observations}
    result = work / "original-i16-macroblock.json"
    result.write_text(json.dumps(receipt, indent=2) + "\n")
    print(result)


if __name__ == "__main__":
    main()
