#!/usr/bin/env python3
"""Compare both original Sony Intra16 chroma planes against stock FFmpeg."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess

from test_original_i16_ac import REFERENCE, TABLE, decode_ac, extend_tail, reference_decoder
from test_original_i16_dc import EXPECTED, SCAN_TO_RASTER, SONY_SHA256, digest, load_rows, require
from test_original_i16_luma import build, decode_luma_ac, raster
from scaling.verify_scaling_lists import expected_from_trace
from test_chroma_and_dc import scaled_dc
from test_i16_first_luma import HEIGHT, WIDTH, software_frame_strips
from test_inverse_scale import expected as scale_ac
from test_reconstruct_block import pack, reconstructed


QPC_HIGH = (29, 30, 31, 32, 32, 33, 34, 34, 35, 35, 36, 36, 37, 37, 37, 38, 38, 38, 39, 39, 39, 39)


def chroma_qp(luma_qp, offset):
    index = max(0, min(51, luma_qp + offset))
    return index if index < 30 else QPC_HIGH[index - 30]


def pps_offsets(headers):
    offsets = {}
    for body in re.split(r"\] Picture Parameter Set\n", headers.read_text())[1:]:
        pps, cb, cr = (int(re.search(rf"\s{key}\s+[01]+ = (-?\d+)", body)[1])
                       for key in ("pic_parameter_set_id", "chroma_qp_index_offset", "second_chroma_qp_index_offset"))
        previous = offsets.setdefault(pps, (cb, cr))
        require(previous == (cb, cr), "PPS ID reused with different chroma offsets")
    return offsets


def chroma_reference(row, tuples, arithmetic):
    first_bit, trace, decode, bypass = reference_decoder(row, tuples, arithmetic)
    luma = decode_luma_ac(trace, decode, bypass)
    begin = luma[-1][3]
    return first_bit + begin[0], begin, decode_chroma(trace, decode, bypass, row["cbp_chroma"])


def decode_chroma(trace, decode, bypass, coded_pattern):
    records = []
    for index in range(10):
        is_dc = index < 2
        if coded_pattern < (1 if is_dc else 2):
            records.append((0, 0, (len(trace.bits), trace.range, trace.offset), [0] * 16))
            continue
        block = (index - 2) % 4
        left = 1 if is_dc or block % 2 == 0 else records[index - 1][0]
        top = 1 if is_dc or block < 2 else records[index - 2][0]
        cbf_context = (97 if is_dc else 101) + left + 2 * top
        syntax = (149, 210, 257, 4) if is_dc else (152, 213, 266, 15)
        coded, mask, _, _, end, levels = decode_ac(trace, decode, bypass, cbf_context, syntax)
        levels = levels[:4] + [0] * 12 if is_dc else raster(levels[:15], SCAN_TO_RASTER[1:])
        records.append((coded, mask, end, levels))
    return records


def original_vectors(args, work):
    manifest_file = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_file.read_text())
    require(manifest["source_sha256"] == SONY_SHA256 == digest(args.clip), "expected original camera source")
    sealed = json.loads(EXPECTED.read_text())
    require(digest(args.seams) == sealed["original_seams_sha256"] and
            digest(args.oracle) == sealed["independent_oracle_sha256"], "original post-DC fixture differs")
    rows = load_rows(args.seams, args.oracle)
    pps = json.loads(args.pps.read_text())["blocks"]
    tuple_rom = [int(value, 16) for value in re.findall(r"17'h([0-9a-f]{5})", TABLE.read_text())]
    arithmetic = runpy.run_path(str(REFERENCE))
    offsets = pps_offsets(args.headers)
    scaling = expected_from_trace(args.headers)
    strips = software_frame_strips(args.clip, args.ffmpeg, work / "ffmpeg.log", width=16, skip_deblock=True)
    expected_hash = sha256()
    stats = Counter()
    vectors = work / "private-vectors.txt"
    with vectors.open("x") as output:
        for index, (row, pps_row) in enumerate(zip(rows, pps, strict=True)):
            au, first_mb, qpy = row["au"], row["first_mb"], row["mb_qpy"]
            require((au, first_mb, qpy) == (pps_row["au"], pps_row["first_mb"], pps_row["mb_qpy"]) and
                    first_mb % (WIDTH // 16) == 0, f"unexpected original slice {index}")
            pps_id = pps_row["pps_id"]
            weights = [[weight for _, weight in sorted((pos, weight) for category, _, pos, weight in scaling[pps_id][2]
                                                        if category == plane + 1)] for plane in range(2)]
            qp = [chroma_qp(qpy, offset) for offset in offsets[pps_id]]
            row = extend_tail(row, args.fixture, manifest, span=512)
            chroma_start, (luma_bits, initial_range, initial_offset), blocks = chroma_reference(row, tuple_rom, arithmetic)
            print(index, initial_range, initial_offset, row["slice_qpy"], row["cbp_chroma"], chroma_start,
                  qp[0], qp[1], pack(weights[0], 8), pack(weights[1], 8), row["tail_hex"], file=output)
            record = manifest["packets"][au]
            strip = strips[record["pts"]]
            for slot, (coded, mask, end, levels) in enumerate(blocks):
                stats["coded_chroma_blocks"] += coded
                stats["signed_chroma_levels"] += mask.bit_count()
                patch = bytes(16)
                if slot >= 2:
                    plane, block = divmod(slot - 2, 4)
                    y, x = divmod(block, 2)
                    start = 16 * HEIGHT + plane * 4 * HEIGHT + first_mb // (WIDTH // 16) * 64 + y * 32 + x * 4
                    patch = bytes(strip[start + row * 8 + col] for row in range(4) for col in range(4))
                    expected_hash.update(patch)
                    dc = list(scaled_dc(blocks[plane][3], True, qp[plane], weights[plane][0]))[block]
                    require(dc < 65536, "chroma DC coefficient overflow")
                    coeff = [dc - 65536 if dc >= 32768 else dc]
                    coeff.extend(scale_ac(4, False, pos // 4, pos % 4, qp[plane], weights[plane][pos], levels[pos])[1]
                                 for pos in range(1, 16))
                    estimate = bytes(reconstructed(coeff, [128] * 16, 4))
                    require(estimate == patch, f"independent chroma reconstruction differs at slice {index} plane {plane} block {block}")
                    stats["matched_chroma_pixels"] += 16
                print(coded, mask, end[0] - luma_bits, end[1], end[2], pack(levels, 16), pack(patch, 8), file=output)
            stats["chroma_source_bits_consumed"] += blocks[-1][2][0] - luma_bits
            stats["intra16_macroblocks"] += 1
    return vectors, stats, expected_hash.hexdigest()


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
    vectors, stats, pixels = original_vectors(args, work)
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    executable, sources = build(work, verilator, chroma=True)
    observations = []
    for stalls in (0, 3):
        line = subprocess.check_output([executable, vectors, str(stalls)], text=True, timeout=60)
        (work / f"stalls-{stalls}.log").write_text(line)
        mb, blocks, matched, shortest, longest = map(int, line.split())
        require((mb, blocks, matched) == (143, 1430, 18304), "incomplete original chroma reconstruction")
        observations.append({"stalls": stalls, "matched_macroblocks": mb, "matched_chroma_dc_and_ac_blocks": blocks,
                             "matched_chroma_pixels": matched, "minimum_model_cycles_per_macroblock": shortest,
                             "maximum_model_cycles_per_macroblock": longest})
    receipt = {"scope": "Cb and Cr of the original Sony Intra16 slice-start macroblocks",
               "physical_hardware": False, "arithmetic_seeded_at_end_of_luma": True,
               "source_sha256": SONY_SHA256, "packet_manifest_sha256": digest(args.fixture / "packet_manifest.json"),
               "post_dc_oracle_sha256": digest(args.oracle), "pps_checkpoints_sha256": digest(args.pps),
               "ffmpeg_sha256": digest(Path(shutil.which(args.ffmpeg) or args.ffmpeg)),
               "compiled_sources_sha256": sources, "stock_predeblock_chroma_sha256": pixels,
               "oracle": dict(stats), "observations": observations}
    result = work / "original-i16-chroma.json"
    result.write_text(json.dumps(receipt, indent=2) + "\n")
    print(result)


if __name__ == "__main__":
    main()
