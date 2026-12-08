#!/usr/bin/env python3
"""Check Sony first coded P/B types against stock modes and CABAC bin strings."""

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
from prepare_sony_skip import read_stock_types
from verify_i_mb_type import CABAC, HERE, DECISION, Trace, build

# Model 0 (cabac_init_idc=0) context initialization coefficients for Sony P/B.
COEFFS = {11: (23, 33), 14: (1, 9), 15: (0, 49), 16: (-37, 118), 17: (5, 57),
          21: (12, 49), 22: (-4, 73), 23: (17, 50), 24: (18, 64), 27: (26, 67),
          30: (-46, 127), 31: (-20, 104), 32: (1, 67),
          36: (-6, 86), 37: (-17, 95), 38: (-6, 61), 39: (9, 45)}
P_CODES = {"000": 0, "011": 1, "010": 2, "001": 3}
B_CODES = {"0": 0, "100": 1, "101": 2, "111110": 11, "111111": 22,
           **{f"11{value:04b}": value + 3 for value in range(8)},
           **{f"11{value:05b}": value - 4 for value in range(16, 26)}}
B_PAIRS = ((1, 1), (2, 2), (1, 2), (2, 1), (1, 3), (2, 3), (3, 1), (3, 2), (3, 3))
P_SUB_CODES = {"1": 0, "00": 1, "011": 2, "010": 3}
B_SUB_CODES = {"0": 0, "100": 1, "101": 2, "11110": 11, "11111": 12,
               **{f"110{value:02b}": value + 3 for value in range(4)},
               **{f"1110{value:02b}": value + 7 for value in range(4)}}
P_SUB = ((1, 8, 8, 1), (2, 8, 4, 1), (2, 4, 8, 1), (4, 4, 4, 1))
B_SUB = ((4, 4, 4, 4), (1, 8, 8, 1), (1, 8, 8, 2), (1, 8, 8, 3),
         (2, 8, 4, 1), (2, 4, 8, 1), (2, 8, 4, 2), (2, 4, 8, 2),
         (2, 8, 4, 3), (2, 4, 8, 3), (4, 4, 4, 1), (4, 4, 4, 2), (4, 4, 4, 3))


def arithmetic_reference(kind, qp, payload, subtypes=False):
    bits = iter(int(bit) for byte in payload for bit in f"{byte:08b}")
    initial = sum(next(bits) << shift for shift in range(8, -1, -1))
    trace = Trace()
    trace.start(initial)
    contexts = {}
    count = 0

    def read(index):
        nonlocal count
        if index not in contexts:
            m, n = COEFFS[index]
            pre = min(126, max(1, (m * qp // 16) + n))
            contexts[index] = (pre - 64, 1) if pre >= 64 else (63 - pre, 0)
        state, mps = contexts[index]
        value, state, mps = trace.bin(DECISION, state, mps, bits=bits)
        contexts[index] = (state, mps)
        count += 1
        return value

    skip = read(11 if kind == "P" else 24)
    if skip:
        raise ValueError("pinned Sony first macroblock unexpectedly used skip")
    if kind == "P":
        # Derive the normalized type by matching the independently transcribed
        # Table 9-37 bin strings, not the RTL's arithmetic normalization.
        prefix = str(read(14))
        if prefix != "0":
            raise ValueError("original Sony P starts should all be inter")
        shape = read(15)
        code = prefix + str(shape) + str(read(17 if shape else 16))
        mb_type = P_CODES[code]
    else:
        code = str(read(27))
        if code != "0":
            code += str(read(30))
            code += str(read(32 if code == "10" else 31))
            while code not in B_CODES and len(code) < 7:
                if code == "111101":
                    raise ValueError("original Sony B starts should all be inter")
                code += str(read(32))
        mb_type = B_CODES[code]
    result = (initial, mb_type, len(trace.bits), count, trace.range, trace.offset)
    if not subtypes or mb_type != (3 if kind == "P" else 22):
        return result, None
    sub = []
    for _ in range(4):
        if kind == "P":
            code = str(read(21))
            if code == "0":
                code += str(read(22))
                if code == "01":
                    code += str(read(23))
            sub.append(P_SUB_CODES[code])
        else:
            code = str(read(36))
            if code == "1":
                code += str(read(37))
                code += str(read(38 if code == "11" else 39))
                while code not in B_SUB_CODES and len(code) < 6:
                    code += str(read(39))
            sub.append(B_SUB_CODES[code])
    return result, (sub, len(trace.bits), count, trace.range, trace.offset)


def geometry(kind, mb_type):
    if kind == "P":
        return ((1, 16, 16, 1, 0), (2, 16, 8, 1, 1), (2, 8, 16, 1, 1), (4, 8, 8, 5, 0))[mb_type]
    if mb_type == 0:
        return (0, 8, 8, 4, 0)
    if mb_type <= 3:
        return (1, 16, 16, mb_type, 0)
    if mb_type == 22:
        return (4, 8, 8, 5, 0)
    width, height = (8, 16) if mb_type % 2 else (16, 8)
    return (2, width, height, *B_PAIRS[(mb_type - 4) // 2])


def check_stock(metadata, stock):
    count, width, height, first, second = metadata
    direction, segmentation = stock
    if first == 4:
        expected_direction, expected_segmentation = "D", " "
    elif first == 5:
        # FFmpeg displays the macroblock-level B_8x8 table flags, not
        # the prediction direction of each submacroblock.
        expected_direction, expected_segmentation = direction, "+"
    else:
        expected_direction = {1: ">", 2: "<", 3: "X"}[first | second]
        expected_segmentation = " " if count == 1 else "-" if width > height else "|"
    if stock != (expected_direction, expected_segmentation):
        raise ValueError(f"predicted mode/geometry {metadata} differs from FFmpeg {stock}")


def pack(lanes, width):
    return sum(value << (width * index) for index, value in enumerate(lanes))


def vectors(fixture, compact, stock_log, destination, subtypes=False):
    manifest = json.loads((fixture / "packet_manifest.json").read_text())
    rows = [row.split() for row in compact.read_text().splitlines()]
    addresses = {int(row[1]) for row in rows}
    width, height = (size // 16 for size in manifest["source_resolution"])
    with stock_log.open() as log:
        stock = read_stock_types(log, width, height, addresses, with_partition=True)
    if set(stock) != {packet["pts"] for packet in manifest["packets"]}:
        raise ValueError("stock macroblocks cannot be joined by original display PTS")
    coverage = Counter()
    modes = Counter()
    sub_macroblocks = Counter()
    sub_modes = Counter()
    keys = set()
    with destination.open("w") as out:
        for au, address, raw, qp, model, first9, skip, payload in rows:
            au, address, raw, qp, model, first9, skip = map(int, (au, address, raw, qp, model, first9, skip))
            if (au, address) in keys or model != 0 or skip != 0:
                raise ValueError("unexpected duplicate, CABAC model or skipped Sony first macroblock")
            keys.add((au, address))
            kind = "P" if raw in (0, 5) else "B"
            picture, macroblocks = stock[manifest["packets"][au]["pts"]]
            if kind != picture:
                raise ValueError(f"stock slice kind mismatch at AU {au}")
            result_fields, sub_fields = arithmetic_reference(kind, qp, bytes.fromhex(payload), subtypes)
            initial, mb_type, bits, count, arange, offset = result_fields
            if first9 != initial:
                raise ValueError(f"CABAC initialization differs at AU {au}, MB {address}")
            result = geometry(kind, mb_type)
            check_stock(result, macroblocks[address])
            fields = (au, address, raw, qp, model, initial, mb_type, *result, bits, count, arange, offset, payload)
            if not subtypes:
                print(*fields, file=out)
            elif sub_fields is not None:
                sub, sub_bits, sub_count, sub_range, sub_offset = sub_fields
                descriptor = [(P_SUB if kind == "P" else B_SUB)[value] for value in sub]
                counts, widths, heights, directions = zip(*descriptor, strict=True)
                if kind == "P" and macroblocks[address][0] != ">":
                    raise ValueError(f"P submacroblock container direction differs from FFmpeg at AU {au}, MB {address}")
                print(*fields, pack(sub, 4), pack(counts, 3), pack(widths, 4), pack(heights, 4),
                      pack(directions, 3), sub_bits, sub_count, sub_range, sub_offset, file=out)
                sub_macroblocks[kind] += 1
                for value in sub:
                    sub_modes[f"{kind}:{value}"] += 1
            coverage[kind] += 1
            modes[f"{kind}:{mb_type}"] += 1
    expected = {(index, address) for index, packet in enumerate(manifest["packets"])
                if stock[packet["pts"]][0] in ("P", "B") for address in addresses}
    if keys != expected or coverage != {"P": 928, "B": 2320}:
        raise ValueError("first P/B vectors do not cover all 3,248 Sony coded slice starts")
    receipt = {"source_sha256": manifest["source_sha256"], "stock_pictures_pts_matched": len(stock),
               "first_coded_macroblocks": dict(sorted(coverage.items())),
               "normalized_mb_types": dict(sorted(modes.items()))}
    if subtypes:
        if sub_macroblocks != {"P": 47, "B": 15}:
            raise ValueError("expected all 62 original P/B subtype handoffs")
        receipt.update({"sub_macroblocks_by_slice_type": dict(sorted(sub_macroblocks.items())),
                        "normalized_sub_mb_types": dict(sorted(sub_modes.items()))})
    return receipt


def verify(fixture, compact, stock, output, verilator, subtypes):
    output.mkdir(mode=0o700)
    vector_file = output / "pb-first-macroblocks.txt"
    receipt = vectors(fixture, compact, stock, vector_file, subtypes)
    leaf = HERE / "avc_cabac_pb_mb_type.sv"
    direct = build(output, verilator, leaf.stem, [leaf], HERE / "pb_mb_type_tb.cpp")
    subprocess.run([str(direct)], check=True)
    sub = HERE / "avc_cabac_sub_mb_type.sv"
    if subtypes:
        sub_direct = build(output, verilator, sub.stem, [sub], HERE / "sub_mb_type_tb.cpp")
        subprocess.run([str(sub_direct)], check=True)
        receipt["directed_subtype_cases"] = 57634
    top = "pb_mb_type_replay_top"
    cabac = [CABAC / f"avc_cabac_{module}.sv" for module in ("slice_feeder", "bin_decoder", "context_init", "context_rom")]
    sources = cabac + [HERE / "avc_cabac_mb_skip.sv", leaf, sub, HERE / f"{top}.sv"]
    joined = build(output, verilator, top, sources, HERE / f"{top}_tb.cpp")
    subprocess.run([str(joined), str(vector_file)] + (["--subtypes"] if subtypes else []), check=True)
    receipt.update({"directed_type_cases": 2528, "result": "PASS"})
    (output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path, help="directory from prepare_native_avc.py")
    parser.add_argument("compact", type=Path, help="prepared vectors.txt from prepare_sony_skip.py")
    parser.add_argument("stock", type=Path, help="ffmpeg-mb.log from prepare_sony_skip.py")
    parser.add_argument("output", type=Path, help="new private output directory")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--subtypes", action="store_true", help="continue through all four sub_mb_type fields")
    args = parser.parse_args()
    verify(args.fixture.resolve(), args.compact.resolve(), args.stock.resolve(), args.output.resolve(),
           args.verilator, args.subtypes)
