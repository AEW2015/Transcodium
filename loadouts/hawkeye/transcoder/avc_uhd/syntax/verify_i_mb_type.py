#!/usr/bin/env python3
"""Verify I-slice first-macroblock syntax on the original Sony CABAC bytes."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
CABAC = HERE.parent / "cabac"
sys.path.insert(0, str(CABAC))
from test_cabac import DECISION, TERMINATE, Trace
from prepare_sony_skip import EPB, START, headers_by_packet, read_stock_types

# H.264 I-slice CABAC initialization coefficients for the contexts reached by
# the first macroblock. Same-slice neighboring macroblocks are unavailable.
I_CONTEXTS = {3: (20, -15), 6: (-28, 127), 7: (-23, 104), 8: (-6, 53),
              9: (-1, 54), 10: (7, 51), 60: (0, 41), 62: (0, 63), 63: (0, 63),
              64: (-9, 83), 67: (-7, 72), 68: (13, 41), 69: (3, 62),
              73: (-17, 127), 74: (-13, 102), 75: (0, 82), 76: (-7, 74),
              77: (-21, 107), 81: (-18, 95), 399: (31, 21)}


def reference(data, qp, prediction=False, qp_delta=False):
    arithmetic = Trace()
    bits = iter(int(bit) for byte in data for bit in f"{byte:08b}")
    initial = sum(next(bits) << shift for shift in range(8, -1, -1))
    if initial > 509:
        raise ValueError("invalid original CABAC start")
    arithmetic.start(initial)
    updates = 0
    contexts = {}

    def read(index):
        nonlocal updates
        if index not in contexts:
            m, n = I_CONTEXTS[index]
            pre = min(126, max(1, (m * qp // 16) + n))
            contexts[index] = (pre - 64, 1) if pre >= 64 else (63 - pre, 0)
        state, mps = contexts[index]
        value, state, mps = arithmetic.bin(DECISION, state, mps, bits=bits)
        contexts[index] = (state, mps)
        updates += 1
        return value

    tx = 0
    if read(3) == 0:
        mb_type = 0
        tx = read(399)
    elif arithmetic.bin(TERMINATE, bits=bits)[0]:
        mb_type = 25
    else:
        luma_present = read(6)
        chroma = 1 + read(8) if read(7) else 0
        pred = 2 * read(9) + read(10)
        mb_type = 1 + pred + 4 * chroma + 12 * luma_present
    type_fields = (initial, mb_type, tx, len(arithmetic.bits), updates, arithmetic.range, arithmetic.offset)
    if not prediction:
        return type_fields, None, None
    if mb_type == 25:
        raise ValueError("I_PCM does not carry intra prediction modes")
    raster = [[0] * 4 for _ in range(4)]
    if mb_type == 0:
        size = 2 if tx else 1
        blocks = [(0, 0), (0, 2), (2, 0), (2, 2)] if tx else [
            (0, 0), (0, 1), (1, 0), (1, 1), (0, 2), (0, 3), (1, 2), (1, 3),
            (2, 0), (2, 1), (3, 0), (3, 1), (2, 2), (2, 3), (3, 2), (3, 3),
        ]
        for row, col in blocks:
            predicted = min(raster[row][col - 1], raster[row - 1][col]) if row and col else 2
            if read(68):
                selected = predicted
            else:
                remainder = sum(read(69) << index for index in range(3))
                selected = remainder + int(remainder >= predicted)
            for y in range(row, row + size):
                for x in range(col, col + size):
                    raster[y][x] = selected
    chroma = read(64)
    if chroma:
        chroma += read(67)
        if chroma == 2:
            chroma += read(67)
    packed = sum(mode << (4 * index) for index, mode in enumerate(mode for row in raster for mode in row))
    prediction_fields = (chroma, f"{packed:016x}", len(arithmetic.bits), updates, arithmetic.range, arithmetic.offset)
    if not qp_delta:
        return type_fields, prediction_fields, None
    if mb_type == 0:
        luma = [0] * 4
        for index in range(4):
            left_clear = index % 2 != 0 and luma[index - 1] == 0
            top_clear = index >= 2 and luma[index - 2] == 0
            luma[index] = read(73 + left_clear + 2 * top_clear)
        cbp_luma = sum(value << index for index, value in enumerate(luma))
        cbp_chroma = 1 + read(81) if read(77) else 0
    else:
        cbp_luma = 15 if mb_type >= 13 else 0
        cbp_chroma = ((mb_type - 1) // 4) % 3
    present = mb_type != 0 or cbp_luma != 0 or cbp_chroma != 0
    delta = 0
    if present and read(60):
        unary = 1
        while read(62 if unary == 1 else 63):
            unary += 1
            if unary > 52:
                raise ValueError("unsupported overlong mb_qp_delta")
        delta = (unary + 1) // 2 if unary % 2 else -(unary // 2)
        if delta > 25:
            raise ValueError("positive mb_qp_delta exceeds the eight-bit limit")
    mb_qpy = (qp + delta) % 52
    qp_fields = (int(present), cbp_luma, cbp_chroma, delta, mb_qpy, len(arithmetic.bits), updates,
                 arithmetic.range, arithmetic.offset)
    return type_fields, prediction_fields, qp_fields


def prefetch_size(ebsp):
    produced = 0
    zeros = 0
    for byte in ebsp:
        if byte == 0:
            zeros += 1
            continue
        produced += zeros if zeros == 2 and byte == 3 else zeros + 1
        zeros = 0
        if produced >= 16:
            return produced
    raise ValueError("slice lacks the original 16-byte prefetch window")


def replay_vectors(fixture, ingress, stock_log, destination, prediction, qp_delta):
    manifest = json.loads((fixture / "packet_manifest.json").read_text())
    packets = headers_by_packet(fixture, manifest, ingress)
    addresses = {fields[0] for packet in packets for fields in packet}
    width, height = (samples // 16 for samples in manifest["source_resolution"])
    with stock_log.open() as log:
        frames = read_stock_types(log, width, height, addresses, with_qp=qp_delta)
    if set(frames) != {record["pts"] for record in manifest["packets"]}:
        raise ValueError("stock decode has missing or unexpected Sony PTS")

    raw = [line.split() for line in (ingress / "sony.log").read_text().splitlines()]
    pps = {int(row[4]): bool(int(row[7])) for row in raw if row[:3] == ["H", "0", "8"]}
    slices = iter([list(map(int, row[1:])) for row in raw if row[:3] in (["H", "0", "1"], ["H", "0", "5"])])
    stock_classes = Counter()
    exact_types = Counter()
    tx_counts = Counter()
    chroma_counts = Counter()
    luma_counts = Counter()
    delta_counts = Counter()
    cbp_counts = Counter()
    residual_vectors = []
    partial_windows = 0
    with (fixture / manifest["payload_filename"]).open("rb") as media, destination.open("w") as output:
        for au, record in enumerate(manifest["packets"]):
            packed = media.read(record["annexb_bytes"])
            kind, stock = frames[record["pts"]]
            for nal in packed.split(START)[1:]:
                if (nal[0] & 31) not in (1, 5):
                    continue
                row = next(slices, None)
                if row is None:
                    raise ValueError("prepared AU outlasted ingress observations")
                address, slice_type, pps_id = row[3:6]
                if slice_type % 5 != 2:
                    continue
                if kind != "I" or not pps[pps_id]:
                    raise ValueError(f"unexpected source picture or transform flag at AU {au}")
                start = row[-1]
                ebsp = nal[1:65]
                rbsp = EPB.sub(b"\x00\x00", ebsp)
                values, prediction_fields, qp_fields = reference(rbsp[start:], row[10], prediction, qp_delta)
                initial, mb_type, tx, used, updates, arange, offset = values
                mb_class = "I_NxN" if mb_type == 0 else "I_PCM" if mb_type == 25 else "I_16x16"
                symbol, stock_qpy = stock[address] if qp_delta else (stock[address], None)
                expected = {"i": "I_NxN", "I": "I_16x16", "P": "I_PCM"}[symbol]
                if mb_class != expected:
                    raise ValueError(f"arithmetic reference and stock type differ at AU {au} MB {address}")
                # Exercise the real ingress prefetch on half the slices. For the
                # other half, start the original continuation at the CABAC seam.
                full = prefetch_size(ebsp)
                end = full if sum(stock_classes.values()) % 2 == 0 else start
                partial_windows += end != full
                fields = (au, address, row[10], initial, mb_type, tx, used, updates, arange, offset, start,
                          rbsp[:end].hex(), rbsp[end:full + 8].hex())
                print(*fields, *(prediction_fields or ()), *(qp_fields or ()), file=output)
                stock_classes[mb_class] += 1
                exact_types[mb_type] += 1
                if mb_type == 0:
                    tx_counts[tx] += 1
                if prediction_fields is not None:
                    chroma_counts[prediction_fields[0]] += 1
                    if mb_type == 0:
                        packed_modes = int(prediction_fields[1], 16)
                        for nibble in ((0, 2, 8, 10) if tx else range(16)):
                            luma_counts[(packed_modes >> (4 * nibble)) & 15] += 1
                if qp_fields is not None:
                    present, luma, chroma, delta, qpy, bit, _, arange, offset = qp_fields
                    if qpy != stock_qpy:
                        raise ValueError(f"QP oracle/stock mismatch at AU {au}, MB {address}: {qpy} != {stock_qpy}")
                    cbp_counts[f"{luma}:{chroma}"] += 1
                    delta_counts[str(delta) if present else "absent"] += 1
                    # A narrow private sample is enough for the next entropy gate.
                    byte_at = start + bit // 8
                    residual_vectors.append({"au": au, "first_mb": address, "mb_type": mb_type,
                                             "slice_qpy": row[10], "mb_qpy": qpy, "qp_delta": delta,
                                             "cbp_luma": luma, "cbp_chroma": chroma,
                                             "left_available": False, "top_available": False,
                                             "cod_range": arange, "cod_offset": offset,
                                             "cabac_bits_consumed": bit, "tail_first_bit": bit % 8,
                                             "tail_hex": rbsp[byte_at:byte_at + 24].hex()})
    if next(slices, None) is not None:
        raise ValueError("ingress observations outlasted the prepared access units")
    receipt = {"source_sha256": manifest["source_sha256"], "stock_pictures_pts_matched": len(frames),
               "original_i_slice_first_macroblocks": sum(stock_classes.values()),
               "stock_matched_classes": dict(sorted(stock_classes.items())),
               "normalized_types_matched_to_arithmetic_oracle": dict(sorted(exact_types.items())),
               "i_nxn_transform_8x8_flags_matched_to_arithmetic_oracle": dict(sorted(tx_counts.items())),
               "cases_with_entropy_bits_arriving_from_continuation": partial_windows}
    if prediction:
        receipt.update({"luma_modes_matched_to_arithmetic_oracle": dict(sorted(luma_counts.items())),
                        "chroma_modes_matched_to_arithmetic_oracle": dict(sorted(chroma_counts.items()))})
    if qp_delta:
        receipt.update({"macroblock_qp_matched_to_stock": len(residual_vectors),
                        "mb_qp_delta_counts": dict(sorted(delta_counts.items())),
                        "coded_luma_chroma_pattern_counts": dict(sorted(cbp_counts.items()))})
        residual_file = destination.with_name("original-i-residual-seams.json")
        residual_file.write_text(json.dumps(residual_vectors, indent=2) + "\n")
    return receipt


def build(output, executable, top, sources, testbench):
    found = shutil.which(executable)
    if found is None:
        raise ValueError(f"cannot find Verilator {executable}")
    verilator = Path(found).absolute()
    env = os.environ.copy()
    root = verilator.parent.parent / "share/verilator"
    if root.is_dir() and verilator.with_name("verilator_bin").is_file():
        env.update(VERILATOR_ROOT=str(root), VERILATOR_BIN="../../bin/verilator_bin")
    obj = output / top
    command = [str(verilator), "--cc", "--exe", "--build", "--Wall", "-j", "2", "--top-module", top,
               "--Mdir", str(obj), f"-I{CABAC}", *map(str, sources), str(testbench)]
    with (output / f"{top}-build.log").open("w") as log:
        subprocess.run(command, check=True, env=env, stdout=log, stderr=subprocess.STDOUT)
    return obj / f"V{top}"


def verify(fixture, ingress, stock_log, output, verilator, prediction, qp_delta):
    output.mkdir(mode=0o700)
    vector_file = output / "original-i-slices.txt"
    receipt = replay_vectors(fixture, ingress, stock_log, vector_file, prediction, qp_delta)
    syntax = HERE / "avc_cabac_i_mb_type.sv"
    leaf = build(output, verilator, "avc_cabac_i_mb_type", [syntax], HERE / "i_mb_type_tb.cpp")
    subprocess.run([str(leaf)], check=True)
    if prediction:
        pred = build(output, verilator, "avc_cabac_i_pred", [HERE / "avc_cabac_i_pred.sv"], HERE / "i_pred_tb.cpp")
        subprocess.run([str(pred)], check=True)
        receipt["directed_prediction_cases"] = 37
    if qp_delta:
        qp = build(output, verilator, "avc_cabac_i_cbp_qp", [HERE / "avc_cabac_i_cbp_qp.sv"], HERE / "i_cbp_qp_tb.cpp")
        subprocess.run([str(qp)], check=True)
        receipt["directed_cbp_qp_cases"] = 785
    sources = [CABAC / f"avc_cabac_{module}.sv" for module in ("slice_feeder", "bin_decoder", "context_init", "context_rom")]
    top = "i_mb_type_replay_top"
    sources += [syntax, HERE / "avc_cabac_i_pred.sv", HERE / "avc_cabac_i_cbp_qp.sv", HERE / f"{top}.sv"]
    joined = build(output, verilator, top, sources, HERE / f"{top}_tb.cpp")
    options = ["--qp"] if qp_delta else ["--prediction"] if prediction else []
    subprocess.run([str(joined), str(vector_file), *options], check=True)
    receipt.update({"directed_type_context_cases": 1792, "directed_bad_cabac_responses": 1, "result": "PASS"})
    (output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path, help="directory from prepare_native_avc.py")
    parser.add_argument("ingress", type=Path, help="passing directory from verify_ingress.py")
    parser.add_argument("stock", type=Path, help="ffmpeg-mb.log from prepare_sony_skip.py")
    parser.add_argument("output", type=Path, help="new private output directory")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--prediction", action="store_true", help="continue through I-slice prediction modes")
    parser.add_argument("--qp", action="store_true", help="continue through CBP/QP using stock qp+mb_type log")
    args = parser.parse_args()
    try:
        verify(args.fixture.resolve(), args.ingress.resolve(), args.stock.resolve(), args.output.resolve(),
               args.verilator, args.prediction or args.qp, args.qp)
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
