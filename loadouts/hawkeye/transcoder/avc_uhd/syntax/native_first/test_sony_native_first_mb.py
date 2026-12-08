#!/usr/bin/env python3
"""Check the live first Sony I-macroblock CABAC from original slice bytes."""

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
AVC = HERE.parents[1]
sys.path[:0] = [str(AVC / "residual"), str(AVC)]

from test_original_i16_ac import EPB, REFERENCE, TABLE, decode_ac, extend_tail, reference_decoder
from test_original_i16_chroma import decode_chroma
from test_original_i16_dc import CABAC, SCAN_TO_RASTER, SONY_SHA256, digest, require
from test_original_i16_luma import decode_luma_ac, raster
from test_original_i8_macroblock import decode_block, source_syntax, source_tables
from test_reconstruct_block import pack


TOP = "avc_i_first_mb_entropy"
RBSP_START = b"\x00\x00\x00\x01"


def original_nal(fixture, manifest, row):
    packet = manifest["packets"][row["au"]]
    with (fixture / manifest["payload_filename"]).open("rb") as stream:
        stream.seek(packet["annexb_offset"])
        annexb = stream.read(packet["annexb_bytes"])
    require(sha256(annexb).hexdigest() == packet["annexb_sha256"], "the source access unit differs from manifest")
    for nal in annexb.split(RBSP_START)[1:]:
        if not nal or nal[0] & 31 not in (1, 5):
            continue
        prefix = EPB.sub(b"\x00\x00", nal[1:12])
        raw = "".join(f"{byte:08b}" for byte in prefix)
        length = raw.index("1")
        first_mb = int(raw[length:2 * length + 1], 2) - 1
        if first_mb == row["first_mb"]:
            return EPB.sub(b"\x00\x00", nal[1:])
    raise ValueError("could not locate the original source slice")


def vector_blocks(row, trace, decode, bypass, tables):
    if row["mb_type"] == 0:
        for block_index in range(4):
            coded = (row["cbp_luma"] >> block_index) & 1
            mask, end, levels = decode_block(trace, decode, bypass, coded, tables)
            yield coded, mask, end, levels
    else:
        coded, mask, _, _, end, dc = decode_ac(trace, decode, bypass, 88, (105, 166, 227, 16))
        yield coded, mask, end, raster(dc, SCAN_TO_RASTER)
        for _, coded, mask, end, levels in decode_luma_ac(trace, decode, bypass):
            yield coded, mask, end, levels
    yield from decode_chroma(trace, decode, bypass, row["cbp_chroma"])


def write_vectors(args, work, manifest, tables):
    source_syntax(args)  # Verifies the paired private syntax vector and post-QP reference hashes.
    source_rows = json.loads(args.seams.read_text())
    syntax_rows = [line.split() for line in args.syntax.read_text().splitlines()]
    rom = [int(value, 16) for value in re.findall(r"17'h([0-9a-f]{5})", TABLE.read_text())]
    arithmetic = runpy.run_path(str(REFERENCE))
    vectors = work / "private-native-slices.txt"
    totals = Counter()
    coefficients = sha256()
    reads = sha256()
    with vectors.open("x") as out:
        for row, syntax in zip(source_rows, syntax_rows, strict=True):
            require((row["au"], row["first_mb"], row["slice_qpy"]) == tuple(map(int, syntax[:3])),
                    "source slice identities differ")
            native = original_nal(args.fixture, manifest, row)
            reads.update(native)
            cabac_start = int(syntax[10])
            prefix = bytes.fromhex(syntax[11])
            require(prefix == native[:len(prefix)] and cabac_start <= len(prefix), "source RBSP prefix differs")
            span = 1024
            extended = extend_tail(row, args.fixture, manifest, span=span)
            source_offset = cabac_start + row["cabac_bits_consumed"] // 8
            require(bytes.fromhex(extended["tail_hex"]) == native[source_offset:source_offset + span],
                    "independent residual checkpoint continuation differs from source")
            first, trace, decode, bypass = reference_decoder(extended, rom, arithmetic, post_qp=True)
            blocks = list(vector_blocks(row, trace, decode, bypass, tables))
            require(len(blocks) == (14 if row["mb_type"] == 0 else 27), "unexpected residual schedule")
            prefix_bytes = len(prefix)
            print(row["au"], row["first_mb"], row["slice_qpy"], cabac_start, prefix_bytes, syntax[3], len(blocks),
                  row["mb_type"], syntax[5], syntax[13], syntax[14], syntax[19], row["cbp_luma"], row["cbp_chroma"],
                  row["qp_delta"], row["mb_qpy"], row["cabac_bits_consumed"], row["cod_range"], row["cod_offset"],
                  native.hex(), file=out)
            for coded, significant, end, levels in blocks:
                consumed, cod_range, cod_offset = end
                packed = pack(levels + [0] * (64 - len(levels)), 16)
                coefficients.update(bytes.fromhex(packed))
                print(coded, significant, row["cabac_bits_consumed"] + consumed, cod_range, cod_offset, packed, file=out)
                totals["signed_levels"] += significant.bit_count()
            tail_bits = (int(bit) for byte in bytes.fromhex(extended["tail_hex"]) for bit in f"{byte:08b}")
            remaining = iter(tail_bits)
            for _ in range(first + len(trace.bits)):
                next(remaining)
            end_flag, *_ = trace.bin(arithmetic["TERMINATE"], bits=remaining)
            require(end_flag == 0, "first macroblock in the original slice must continue")
            final_bits = row["cabac_bits_consumed"] + len(trace.bits)
            print(end_flag, final_bits, trace.range, trace.offset, file=out)
            totals["source_bytes"] += len(native)
            totals["syntax_bits"] += row["cabac_bits_consumed"]
            totals["through_terminate_bits"] += final_bits
            totals["blocks"] += len(blocks)
            totals["intra8" if row["mb_type"] == 0 else "intra16"] += 1
    return vectors, {"source_slice_rbsp_sha256": reads.hexdigest(), "coefficient_raster_sha256": coefficients.hexdigest(),
                     **totals}


def build(work, verilator, macroblocks=1):
    env = runpy.run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    syntax = AVC / "syntax"
    residual = AVC / "residual"
    sources = [HERE / name for name in ("avc_cabac_residual_context.sv", f"{TOP}.sv", f"{TOP}_tb.cpp")]
    sources += [CABAC / name for name in ("avc_cabac_context_init.sv", "avc_cabac_context_rom.sv",
                                          "avc_cabac_slice_feeder.sv", "avc_cabac_bin_decoder.sv")]
    sources += [syntax / name for name in ("avc_cabac_i_mb_type.sv", "avc_cabac_i_pred.sv", "avc_cabac_i_cbp_qp.sv")]
    sources += [residual / name for name in ("avc_cabac_i16_macroblock420.sv", "avc_cabac_i8_macroblock420.sv",
                                             "avc_cabac_i16_luma_dc.sv", "avc_cabac_i16_luma_ac.sv",
                                             "avc_cabac_i16_dc_map.sv", "avc_cabac_i16_ac_map.sv",
                                             "avc_cabac_i16_dc_level.sv", "avc_cabac_luma8_residual.sv",
                                             "avc_cabac_chroma420_residual.sv")]
    with (work / "build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "2",
                        "--Mdir", work / "obj", "--top-module", TOP, f"-I{CABAC}", f"-GMAX_MACROBLOCKS={macroblocks}",
                        *sources], env=env(verilator),
                       stdout=output, stderr=subprocess.STDOUT, check=True, timeout=180)
    return work / "obj" / f"V{TOP}", {path.name: digest(path) for path in sources}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="new private output directory")
    parser.add_argument("clip", type=Path, help="unmodified Sony MP4")
    parser.add_argument("fixture", type=Path, help="verified private Annex B fixture")
    parser.add_argument("seams", type=Path, help="verified post-QP reference results, used only to compare outputs")
    parser.add_argument("syntax", type=Path, help="verified original-i-slices.txt replay metadata")
    parser.add_argument("ffmpeg_source", type=Path, help="unpacked FFmpeg 8.0 source for independent CABAC tables")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    require(manifest["source_sha256"] == SONY_SHA256 == digest(args.clip), "expected the original camera clip")
    tables, tables_sha = source_tables(args.ffmpeg_source)
    vectors, totals = write_vectors(args, work, manifest, tables)
    executable, sources = build(work, Path(shutil.which(args.verilator) or args.verilator).absolute())
    observations = []
    for gap in (0, 3):
        report = subprocess.check_output([executable, vectors, str(gap)], text=True, timeout=120)
        (work / f"gaps-{gap}.log").write_text(report)
        slices, blocks, bits, end_flags, recovery, shortest, longest = map(int, report.split())
        require((slices, blocks, bits, end_flags, recovery) ==
                (232, totals["blocks"], totals["through_terminate_bits"], 232, 1), "native replay is incomplete")
        observations.append({"gap_cycles": gap, "matched_slice_starts": slices, "matched_residual_blocks": blocks,
                             "matched_bits_through_terminate": bits, "real_end_of_slice_zero": end_flags,
                             "truncated_then_recovered": recovery,
                             "minimum_entropy_cycles_through_last_block": shortest,
                             "maximum_entropy_cycles_through_last_block": longest})
    receipt = {"scope": "Native Sony RBSP feeder through type, prediction, CBP, QP, I16/I8 residuals and actual terminate",
               "physical_hardware": False, "cabac_post_qp_seed_in_rtl": False, "rtl_pixel_reconstruction": False,
               "source_sha256": SONY_SHA256, "packet_manifest_sha256": digest(manifest_path),
               "syntax_reference_sha256": digest(args.syntax), "post_qp_reference_sha256": digest(args.seams),
               "ffmpeg_tables_sha256": tables_sha, "compiled_sources_sha256": sources,
               **totals, "observations": observations}
    result = work / "sony-native-first-mb.json"
    result.write_text(json.dumps(receipt, indent=2) + "\n")
    print(result)


if __name__ == "__main__":
    main()
