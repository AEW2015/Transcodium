#!/usr/bin/env python3
"""Replay original Sony Intra8 CABAC and complete 4:2:0 pixels against stock FFmpeg."""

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

from test_original_i16_ac import REFERENCE, TABLE, extend_tail, reference_decoder
from test_original_i16_dc import CABAC, HERE, SONY_SHA256, digest, require, stage_arithmetic

sys.path.insert(0, str(HERE.parent))

from scaling.verify_scaling_lists import expected_from_trace
from test_i16_first_luma import HEIGHT, WIDTH, software_frame_strips
from test_original_i16_chroma import chroma_qp, decode_chroma, pps_offsets
from test_reconstruct_block import pack


TOP = "original_i8_macroblock_tb"
POST_QP_SHA256 = "65b7e7c968730906b310539f80bf658185c85de34680a96ec3905eed638ec733"
SYNTAX_VECTORS_SHA256 = "4ff663fc5ba52f1cd04ae049e3a94ff111d0cde1249eadeba5cc313d65b63a07"


def source_tables(root):
    source = root / "libavcodec"
    sections = [
        (source / "h264_cabac.c", r"significant_coeff_flag_offset_8x8\[2\]\[63\] = {\s*{([^}]+)}"),
        (source / "cabac.c", r"// last_coeff_flag_offset_8x8\s*([^}]+)}"),
        (source / "mathtables.c", r"ff_zigzag_direct\[64\] = {([^}]+)}"),
    ]
    values = [[int(value) for value in re.findall(r"\d+", re.search(pattern, path.read_text())[1])]
              for path, pattern in sections]
    require(list(map(len, values)) == [63, 63, 64], "invalid progressive FFmpeg CABAC/scan table lengths")
    require(sorted(values[-1]) == list(range(64)), "invalid FFmpeg progressive 8x8 scan")
    return values, {path.name: digest(path) for path, _ in sections}


def decode_block(trace, decode, bypass, coded, tables):
    sig, last, raster = tables
    selected = []
    if coded:
        for position in range(63):
            if decode(402 + sig[position]):
                selected.append(position)
                if decode(417 + last[position]):
                    break
        else:
            selected.append(63)
    levels = [0] * 64
    equal_one = greater_one = 0
    for position in reversed(selected):
        magnitude = 1 + decode(426 + (0 if greater_one else min(equal_one + 1, 4)))
        if magnitude > 1:
            continuation = 431 + min(greater_one, 4)
            while magnitude < 15 and decode(continuation):
                magnitude += 1
            if magnitude == 15:
                order = 0
                while bypass():
                    order += 1
                suffix = sum(bypass() << bit for bit in reversed(range(order)))
                magnitude = 14 + (1 << order) + suffix
        levels[raster[position]] = -magnitude if bypass() else magnitude
        equal_one += magnitude == 1
        greater_one += magnitude > 1
    return sum(1 << position for position in selected), (len(trace.bits), trace.range, trace.offset), levels


def source_syntax(args):
    require(digest(args.seams) == POST_QP_SHA256 and digest(args.syntax) == SYNTAX_VECTORS_SHA256,
            "the replay requires the verified original post-QP state and mode vectors")
    modes = {}
    for line in args.syntax.read_text().splitlines():
        fields = line.split()
        if int(fields[4]) != 0:
            continue
        au, first_mb = map(int, fields[:2])
        require(fields[5] == "1" and fields[13] == "0", "expected Intra8 and chroma DC at the source slice start")
        source_modes = int(fields[14], 16)
        modes[au, first_mb] = [(source_modes >> (4 * index)) & 15 for index in (0, 2, 8, 10)]
    rows = [row for row in json.loads(args.seams.read_text()) if row["mb_type"] == 0]
    require(len(rows) == len(modes) == 89, "expected the complete source Intra8 slice-start set")
    return rows, modes


def source_weights(headers):
    trace = headers.read_text()
    packets = re.split(r"(?m)^\[trace_headers @ [^\]]+\] Packet: \d+ bytes[^\n]*\n", trace)[1:]
    require(len(packets) == 435, "unexpected packet count")
    by_address = {}
    for au, packet in enumerate(packets):
        slices = re.split(r"\[trace_headers @ [^\]]+\] Slice Header\n", packet)[1:]
        require(len(slices) == 8, "unexpected slice count")
        for body in slices:
            address, pps = (int(re.search(rf"\s{key}\s+[01]+ = (\d+)", body)[1])
                            for key in ("first_mb_in_slice", "pic_parameter_set_id"))
            by_address[au, address] = pps
    matrices = {}
    for pps, (_, _, entries) in expected_from_trace(headers).items():
        for category, count in ((6, 64), (1, 16), (2, 16)):
            ordered = sorted((position, weight) for matrix, _, position, weight in entries if matrix == category)
            require([position for position, _ in ordered] == list(range(count)), "missing inverse scaling list")
            matrices[pps, category] = [weight for _, weight in ordered]
    return by_address, matrices


def write_vectors(args, work, manifest, tables):
    rows, modes = source_syntax(args)
    addresses, matrices = source_weights(args.headers)
    offsets = pps_offsets(args.headers)
    tuples = [int(value, 16) for value in re.findall(r"17'h([0-9a-f]{5})", TABLE.read_text())]
    arithmetic = runpy.run_path(str(REFERENCE))
    stock = software_frame_strips(args.clip, args.ffmpeg, work / "stock.log", width=16)
    stats = Counter()
    mode_counts = Counter()
    luma_hash, chroma_hash = sha256(), sha256()
    vectors = work / "private-vectors.txt"
    with vectors.open("x") as output:
        for index, row in enumerate(rows):
            address = row["au"], row["first_mb"]
            mb_y, mb_x = divmod(row["first_mb"], WIDTH // 16)
            require(not mb_x and row["cbp_luma"] == 15, "expected a fully coded row-aligned Intra8 slice start")
            mode = modes[address]
            mode_counts.update(mode)
            pts = manifest["packets"][row["au"]]["pts"]
            strip = stock[pts]
            expected = strip[256 * mb_y:256 * (mb_y + 1)]
            luma_hash.update(expected)
            row = extend_tail(row, args.fixture, manifest, span=1024)
            first_bit, trace, decode, bypass = reference_decoder(row, tuples, arithmetic, post_qp=True)
            pps = addresses[address]
            qp = [chroma_qp(row["mb_qpy"], offset) for offset in offsets[pps]]
            print(index, row["cod_range"], row["cod_offset"], row["slice_qpy"], row["mb_qpy"], row["cbp_luma"],
                  first_bit, pack(matrices[pps, 6], 8), int(pack(mode, 4), 16), row["cbp_chroma"], *qp,
                  pack(matrices[pps, 1], 8), pack(matrices[pps, 2], 8), row["tail_hex"], file=output)
            for block in range(4):
                coded = (row["cbp_luma"] >> block) & 1
                mask, end, levels = decode_block(trace, decode, bypass, coded, tables)
                x, y = 8 * (block % 2), 8 * (block // 2)
                patch = [expected[16 * py + px] for py in range(y, y + 8) for px in range(x, x + 8)]
                print(coded, mask, *end, pack(levels, 16), pack(patch, 8), file=output)
                stats["coded_8x8"] += coded
                stats["signed_luma_levels"] += mask.bit_count()
            after_luma = len(trace.bits)
            stats["luma_source_bits_consumed"] += after_luma
            for slot, (coded, mask, end, levels) in enumerate(decode_chroma(trace, decode, bypass, row["cbp_chroma"])):
                patch = bytes(16)
                if slot >= 2:
                    plane, block = divmod(slot - 2, 4)
                    y, x = divmod(block, 2)
                    start = 16 * HEIGHT + plane * 4 * HEIGHT + 64 * mb_y + 32 * y + 4 * x
                    patch = bytes(strip[start + row * 8 + col] for row in range(4) for col in range(4))
                    chroma_hash.update(patch)
                print(coded, mask, *end, pack(levels + [0] * 48, 16), pack(list(patch) + [0] * 48, 8), file=output)
                stats["coded_chroma_blocks"] += coded
                stats["signed_chroma_levels"] += mask.bit_count()
            after_chroma = len(trace.bits)
            stats["chroma_source_bits_consumed"] += after_chroma - after_luma
            bit_string = "".join(f"{byte:08b}" for byte in bytes.fromhex(row["tail_hex"]))
            remaining = iter(map(int, bit_string[first_bit + len(trace.bits):]))
            value = trace.bin(arithmetic["TERMINATE"], bits=remaining)[0]
            require(value == 0, f"real first-macroblock end flag was nonzero at {address}")
            print(value, len(trace.bits), trace.range, trace.offset, file=output)
            stats["terminate_source_bits_consumed"] += len(trace.bits) - after_chroma
    return vectors, {**stats, "luma_prediction_modes": dict(sorted(mode_counts.items())),
                     "stock_i_pictures": len(stock), "stock_luma_sha256": luma_hash.hexdigest(),
                     "stock_chroma_sha256": chroma_hash.hexdigest()}


def build(work, verilator):
    arithmetic = work / "avc_cabac_bin_decoder.sv"
    stage_arithmetic(arithmetic)
    env = runpy.run_path(str(HERE.parents[2] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    sources = [arithmetic, CABAC / "avc_cabac_context_rom.sv", CABAC / "avc_cabac_context_init.sv"]
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    sources += [HERE.parent / filename for filename in ("avc_uhd_dc_transform.sv", "avc_uhd_inverse_scale.sv", "avc_uhd_reconstruct_block.sv",
                                                       "avc_uhd_intra8_predict.sv", "avc_uhd_intra8_reconstruct.sv",
                                                       "avc_uhd_intra8_slice_luma.sv",
                                                       "avc_uhd_i16_chroma_reconstruct.sv")]
    sources += [HERE / filename for filename in ("avc_cabac_i16_dc_level.sv", "avc_cabac_luma8_residual.sv",
                                                 "avc_cabac_i8_macroblock420.sv", "avc_cabac_chroma420_residual.sv",
                                                 "original_cabac_seed_backend.sv", f"{TOP}.sv", f"{TOP}.cpp")]
    with (work / "build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "2",
                        "--Mdir", work / "obj", "--top-module", TOP, f"-I{CABAC}", lint, *sources],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=180)
    return work / "obj" / f"V{TOP}", {path.name: digest(path) for path in sources}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="new private output directory")
    parser.add_argument("clip", type=Path, help="the original Sony MP4")
    parser.add_argument("fixture", type=Path, help="prepared native Annex B directory")
    parser.add_argument("seams", type=Path, help="verified original-i-residual-seams.json from syntax replay")
    parser.add_argument("syntax", type=Path, help="verified original-i-slices.txt from the same syntax replay")
    parser.add_argument("headers", type=Path, help="original FFmpeg trace_headers log")
    parser.add_argument("ffmpeg_source", type=Path, help="unpacked FFmpeg 8.0 source for independent CABAC tables")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    manifest_file = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_file.read_text())
    require(manifest["source_sha256"] == SONY_SHA256 == digest(args.clip), "expected original camera source")
    tables, reference_hashes = source_tables(args.ffmpeg_source)
    vectors, stats = write_vectors(args, work, manifest, tables)
    executable, sources = build(work, Path(shutil.which(args.verilator) or args.verilator).absolute())
    observations = []
    for stalls in (0, 3):
        report = subprocess.check_output([executable, vectors, str(stalls)], text=True, timeout=60)
        (work / f"stalls-{stalls}.log").write_text(report)
        macroblocks, blocks, pixels, shortest, longest = map(int, report.split())
        require((macroblocks, blocks, pixels) == (89, 1246, 34176), "incomplete source Intra8 reconstruction")
        observations.append({"stalls": stalls, "matched_macroblocks": macroblocks, "matched_residual_blocks": blocks,
                             "matched_luma_8x8_blocks": 4 * macroblocks, "matched_luma_pixels": 256 * macroblocks,
                             "matched_chroma_pixels": 128 * macroblocks, "matched_i420_pixels": pixels,
                             "actual_end_flags_zero": macroblocks, "minimum_model_cycles_per_macroblock": shortest,
                             "maximum_model_cycles_per_macroblock": longest})
    receipt = {"scope": "All Y, Cb, and Cr blocks and the live terminate bin of each original Sony Intra8 slice-start macroblock",
               "physical_hardware": False, "arithmetic_seeded_at_post_qp": True, "source_sha256": SONY_SHA256,
               "packet_manifest_sha256": digest(manifest_file), "source_post_qp_sha256": POST_QP_SHA256,
               "source_syntax_vectors_sha256": SYNTAX_VECTORS_SHA256, "trace_headers_sha256": digest(args.headers),
               "ffmpeg_sha256": digest(Path(shutil.which(args.ffmpeg) or args.ffmpeg)),
               "ffmpeg_reference_tables_sha256": reference_hashes,
               "compiled_sources_sha256": sources, **stats, "observations": observations}
    result = work / "original-i8-macroblock.json"
    result.write_text(json.dumps(receipt, indent=2) + "\n")
    print(result)


if __name__ == "__main__":
    main()
