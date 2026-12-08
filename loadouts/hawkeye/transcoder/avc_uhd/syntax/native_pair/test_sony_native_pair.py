#!/usr/bin/env python3
"""Compare the live first two Sony macroblocks to arithmetic and unscaled FFmpeg levels."""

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
sys.path.insert(0, str(HERE.parent / "native_first"))
from test_sony_native_first_mb import (TABLE, REFERENCE, SCAN_TO_RASTER, SONY_SHA256, build, decode_ac, decode_block,
                                       digest, original_nal, pack, raster, require, source_syntax, source_tables)
from test_original_i16_luma import BLOCK_COORDINATES
from sony_pair_reference import SOURCE_ARCHIVE_SHA256, reference


class Cabac:
    def __init__(self, data, qp, rom, arithmetic):
        self.bits = iter(int(bit) for byte in data for bit in f"{byte:08b}")
        self.initial = sum(next(self.bits) << index for index in reversed(range(9)))
        self.trace = arithmetic["Trace"]()
        self.trace.start(self.initial)
        require(self.trace.active, "invalid native CABAC initial offset")
        self.qp = qp
        self.rom = rom
        self.arithmetic = arithmetic
        self.contexts = {}

    def decision(self, index):
        if index not in self.contexts:
            word = self.rom[index]
            require(word >> 16 == 1, f"undefined CABAC context {index}")
            m, n = (int.from_bytes(bytes([part]), signed=True) for part in ((word >> 8) & 255, word & 255))
            pre = min(126, max(1, (m * self.qp // 16) + n))
            self.contexts[index] = (pre - 64, 1) if pre >= 64 else (63 - pre, 0)
        value, state, mps = self.trace.bin(self.arithmetic["DECISION"], *self.contexts[index], bits=self.bits)
        self.contexts[index] = (state, mps)
        return value

    def bypass(self):
        return self.trace.bin(self.arithmetic["BYPASS"], bits=self.bits)[0]

    def terminate(self):
        return self.trace.bin(self.arithmetic["TERMINATE"], bits=self.bits)[0]

    def position(self):
        return len(self.trace.bits), self.trace.range, self.trace.offset


def syntax(cabac, left):
    decide = cabac.decision
    modes = [0] * 16
    transform_8x8 = 0
    if decide(3 + bool(left and left["type"] != 0)) == 0:
        mb_type = 0
        transform_8x8 = decide(399 + bool(left and left["tx8"]))
        require(transform_8x8, "the native pair expects an Intra8 transform for each I_NxN")
        for y in (0, 2):
            for x in (0, 2):
                if not y or (not x and left is None):
                    predictor = 2
                else:
                    aside = modes[y * 4 + x - 1] if x else left["modes"][y * 4 + 3] if left["tx8"] else 2
                    predictor = min(aside, modes[(y - 1) * 4 + x])
                if decide(68):
                    mode = predictor
                else:
                    remaining = sum(decide(69) << index for index in range(3))
                    mode = remaining + (remaining >= predictor)
                for row in (y, y + 1):
                    modes[row * 4 + x:row * 4 + x + 2] = [mode, mode]
    else:
        require(cabac.terminate() == 0, "unexpected PCM in native pair")
        luma = 15 * decide(6)
        chroma = 1 + decide(8) if decide(7) else 0
        mode = 2 * decide(9) + decide(10)
        mb_type = 1 + mode + 4 * chroma + 12 * bool(luma)

    chroma_mode = decide(64 + bool(left and left["chroma_mode"]))
    if chroma_mode:
        chroma_mode += decide(67)
        if chroma_mode == 2:
            chroma_mode += decide(67)
    if mb_type == 0:
        coded = []
        left_luma = left["luma"] if left else 15
        for index in range(4):
            horizontal = coded[index - 1] if index & 1 else (left_luma >> (index + 1)) & 1
            vertical = coded[index - 2] if index >= 2 else 1
            coded.append(decide(73 + (not horizontal) + 2 * (not vertical)))
        luma = sum(value << bit for bit, value in enumerate(coded))
        left_chroma = left["chroma"] if left else 0
        chroma = 1 + decide(81 + (left_chroma == 2)) if decide(77 + (left_chroma != 0)) else 0
    present = bool(mb_type or luma or chroma)
    delta = 0
    if present and decide(60 + bool(left and left["delta"])):
        unary = 1
        while decide(62 if unary == 1 else 63):
            unary += 1
            require(unary <= 52, "invalid source QP unary width")
        delta = (unary + 1) // 2 if unary & 1 else -(unary // 2)
    qp = ((left["qp"] if left else cabac.qp) + delta) % 52
    return {"type": mb_type, "tx8": transform_8x8, "chroma_mode": chroma_mode, "modes": modes, "luma": luma,
            "chroma": chroma, "present": int(present), "delta": delta, "qp": qp, "cabac": cabac.position()}


def residual(cabac, header, left, tables):
    blocks, coded = [], {}
    previous = left["coded"] if left else {}
    is_i8 = header["tx8"]
    trace, decode, bypass = cabac.trace, cabac.decision, cabac.bypass

    def small(category, block, context, parameters, scan, used):
        if used:
            cbf, mask, _, _, end, levels = decode_ac(trace, decode, bypass, context, parameters)
        else:
            cbf, mask, end, levels = 0, 0, cabac.position(), [0] * 16
        blocks.append((category, block, cbf, mask, end, raster(levels[:len(scan)], scan), scan))
        return cbf

    if is_i8:
        for index in range(4):
            present = (header["luma"] >> index) & 1
            mask, end, levels = decode_block(trace, decode, bypass, present, tables)
            blocks.append((5, index * 4, present, mask, end, levels, tables[-1]))
            x, y = 2 * (index % 2), 2 * (index // 2)
            coded.update({(0, x + col, y + row): present for row in (0, 1) for col in (0, 1)})
    else:
        coded["y_dc"] = small(0, 48, 87 + previous.get("y_dc", 0 if left else 1), (105, 166, 227, 16),
                               SCAN_TO_RASTER, True)
        for index, (x, y) in enumerate(BLOCK_COORDINATES):
            aside = coded[0, x - 1, y] if x else previous.get((0, 3, y), 1)
            above = coded[0, x, y - 1] if y else 1
            coded[0, x, y] = small(1, index, 89 + aside + 2 * above, (120, 181, 237, 15),
                                    SCAN_TO_RASTER[1:], (header["luma"] >> (index // 4)) & 1)
    for plane in (1, 2):
        coded[plane, "dc"] = small(3, 48 + plane, 99 + previous.get((plane, "dc"), 1), (149, 210, 257, 4),
                                    range(4), header["chroma"] != 0)
    for plane in (1, 2):
        for index in range(4):
            x, y = index % 2, index // 2
            aside = coded[plane, x - 1, y] if x else previous.get((plane, 1, y), 1)
            above = coded[plane, x, y - 1] if y else 1
            coded[plane, x, y] = small(4, 16 * plane + index, 101 + aside + 2 * above, (152, 213, 266, 15),
                                       SCAN_TO_RASTER[1:], header["chroma"] == 2)
    return blocks, coded


def compare_ffmpeg(header, blocks, stop, stock, identity):
    packed_modes = int(pack(header["modes"], 4), 16)
    require(stock["header"] == [header["type"], header["tx8"], header["qp"], header["delta"], header["luma"],
                                header["chroma"], header["chroma_mode"], packed_modes],
            f"standalone arithmetic header differs from native FFmpeg at {identity}")
    observed = sorted([category, block, index, levels[position]] for category, block, _, _, _, levels, scan in blocks
                      for index, position in enumerate(scan) if levels[position])
    require(observed == stock["levels"], f"all-coefficient reference differs from native FFmpeg at {identity}")
    require(stop == stock["end"] == 0, f"actual terminate bin differs from native FFmpeg at {identity}")
    return packed_modes


def write_vectors(args, work, manifest, tables, stock):
    source_syntax(args)
    rows = json.loads(args.seams.read_text())
    packed = [line.split() for line in args.syntax.read_text().splitlines()]
    rom = [int(value, 16) for value in re.findall(r"17'h([0-9a-f]{5})", TABLE.read_text())]
    arithmetic = runpy.run_path(str(REFERENCE))
    vectors = work / "private-native-pairs.txt"
    totals, combinations, modes = Counter(), Counter(), Counter()
    coefficient_digest = sha256()
    with vectors.open("x") as out:
        for row, prior in zip(rows, packed, strict=True):
            au, address, slice_qp = (row[key] for key in ("au", "first_mb", "slice_qpy"))
            native = original_nal(args.fixture, manifest, row)
            cabac_start, prefix_size = int(prior[10]), len(bytes.fromhex(prior[11]))
            require(native.startswith(bytes.fromhex(prior[11])), "first-slice original prefix differs")
            cabac = Cabac(native[cabac_start:], slice_qp, rom, arithmetic)
            require(cabac.initial == int(prior[3]), "first-slice initial offset differs")
            left = None
            for offset in (0, 1):
                header = syntax(cabac, left)
                if offset == 0:
                    require(header["cabac"] == (row["cabac_bits_consumed"], row["cod_range"], row["cod_offset"]),
                            "standalone arithmetic differs at verified first post-QP boundary")
                blocks, header["coded"] = residual(cabac, header, left, tables)
                stop = cabac.terminate()
                packed_modes = compare_ffmpeg(header, blocks, stop, stock[au, address + offset], (au, address + offset))
                fields = [len(blocks), header["type"], header["tx8"], header["chroma_mode"], f"{packed_modes:016x}",
                          header["present"], header["luma"], header["chroma"], header["delta"], header["qp"],
                          *header["cabac"]]
                if offset == 0:
                    print(au, address, slice_qp, cabac_start, prefix_size, cabac.initial, *fields, native.hex(), file=out)
                else:
                    print(*fields, file=out)
                    combinations[f"i{8 if left['tx8'] else 16}_to_i{8 if header['tx8'] else 16}"] += 1
                    modes[f"{header['type']}:{header['chroma_mode']}"] += 1
                    totals["qp_delta_changed_in_second_macroblock"] += header["delta"] != 0
                    totals["second_macroblock_cabac_bits"] += cabac.position()[0] - after_first
                for _, _, coded, significant, boundary, levels, _ in blocks:
                    wide = pack(levels + [0] * (64 - len(levels)), 16)
                    coefficient_digest.update(bytes.fromhex(wide))
                    totals["signed_levels"] += significant.bit_count()
                    print(coded, significant, *boundary, wide, file=out)
                print(stop, *cabac.position(), file=out)
                totals["blocks"] += len(blocks)
                after_first = cabac.position()[0]
                left = header
            totals["paired_cabac_bits"] += after_first
    return vectors, {**totals, "macroblock_pair_types": dict(sorted(combinations.items())),
                     "second_macroblock_mode_counts": dict(sorted(modes.items())),
                     "coefficient_raster_sha256": coefficient_digest.hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="fresh private scratch directory")
    parser.add_argument("clip", type=Path)
    parser.add_argument("fixture", type=Path, help="verified native AVC Annex B fixture")
    parser.add_argument("seams", type=Path, help="previous verified syntax replay original-i-residual-seams.json")
    parser.add_argument("syntax", type=Path, help="previous verified syntax replay original-i-slices.txt")
    parser.add_argument("archive", type=Path, help="pinned FFmpeg 8.0 distribution archive")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--jobs", type=int, default=6)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    require(manifest["source_sha256"] == SONY_SHA256 == digest(args.clip), "expected original Sony camera MP4")
    log = reference(args.fixture, manifest, json.loads(args.seams.read_text()), args.archive, work / "stock-oracle", args.jobs)
    raw_reference = json.loads(log.read_text())
    observed = {(row["au"], row["address"]): row for row in raw_reference["macroblocks"]}
    tables, tables_sha = source_tables(work / "stock-oracle/src")
    vectors, totals = write_vectors(args, work, manifest, tables, observed)
    executable, sources = build(work, Path(shutil.which(args.verilator) or args.verilator).absolute(), macroblocks=2)
    observations = []
    for stalls in (0, 3):
        report = subprocess.check_output([executable, vectors, str(stalls), "2"], text=True, timeout=120)
        (work / f"gaps-{stalls}.log").write_text(report)
        slices, blocks, bits, end_flags, recovery, shortest, longest = map(int, report.split())
        require((slices, blocks, bits, end_flags, recovery) ==
                (232, totals["blocks"], totals["paired_cabac_bits"], 464, 1), "pair verification is incomplete")
        observations.append({"gap_cycles": stalls, "matched_slice_pairs": slices, "matched_macroblocks": 2 * slices,
                             "matched_blocks": blocks, "matched_bits_through_second_terminate": bits,
                             "actual_terminate_zeros": end_flags, "truncated_then_recovered": recovery,
                             "minimum_cycles_through_last_block": shortest, "maximum_cycles_through_last_block": longest})
    receipt = {"scope": "First two original Sony macroblocks per I slice with one live CABAC start and retained left context",
               "physical_hardware": False, "rtl_pixel_reconstruction": False, "single_native_cabac_init_per_slice": True,
               "source_sha256": SONY_SHA256, "packet_manifest_sha256": digest(manifest_path),
               "native_ffmpeg_coefficient_probe_sha256": digest(log), "rom_tables_sha256": tables_sha,
               "ffmpeg_source_archive_sha256": SOURCE_ARCHIVE_SHA256,
               "ffmpeg_instrumented_sources_sha256": raw_reference["instrumented_sources_sha256"],
               "compiled_sources_sha256": sources, **totals, "observations": observations}
    destination = work / "sony-native-pair.json"
    destination.write_text(json.dumps(receipt, indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
