#!/usr/bin/env python3
"""Replay original second-row Sony Intra8 macroblocks using causal top and left edges."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "native_row"))
import test_sony_native_row as row
from test_intra8_predict import reference as predict
from test_inverse_scale import expected as scale
from test_reconstruct_block import reconstructed


TOP = "avc_uhd_intra8_two_edges"
LEFT = AVC / "syntax/native_pair/pixels/avc_uhd_intra8_left_luma.sv"
EXPECTED_ADDRESSES = [253, 264, 265, 266, 267, 274, 280, 281, 282, 285, 286, 287, 288, 302, 469, 474]


def samples(frame, x, y, count=1):
    start = y * row.WIDTH + x
    return list(frame[start:start + count])


def independent_pixels(frame, x, y, quadrant, mode, qp, weights, raw):
    dx, dy = 8 * (quadrant % 2), 8 * (quadrant // 2)
    bx, by = x + dx, y + dy
    above = samples(frame, bx, by - 1, 16)
    west = [samples(frame, bx - 1, by + offset)[0] for offset in range(8)]
    northwest = samples(frame, bx - 1, by - 1)[0]
    upper_right = quadrant != 3
    error, prediction = predict(mode, True, upper_right, True, True, above, west, northwest)
    row.require(not error, "original mode had unavailable reference samples")
    scaled = [scale(8, False, index // 8, index % 8, qp, weight, level)
              for index, (weight, level) in enumerate(zip(weights, raw, strict=True))]
    row.require(not any(error for error, _ in scaled), "native luma8 inverse scaling overflow")
    pixels = reconstructed([coefficient for _, coefficient in scaled], prediction, 8)
    stock = [pixel for subrow in range(8) for pixel in samples(frame, bx, by + subrow, 8)]
    row.require(pixels == stock, f"analytic I8 prediction/residual differs from stock at {x},{y}, block {quadrant}")

    tr_effect = False
    if quadrant == 1:
        _, without_right = predict(mode, True, False, True, True, above, west, northwest)
        tr_effect = without_right != prediction
    br_effect = False
    if quadrant == 3:
        _, with_future_pixels = predict(mode, True, True, True, True, above, west, northwest)
        br_effect = with_future_pixels != prediction
    tl_effect = False
    if quadrant == 0:
        invalid, without_corner = predict(mode, True, True, True, False, above, west, northwest)
        tl_effect = invalid or without_corner != prediction
    return stock, tl_effect, tr_effect, br_effect


def vectors(work, native_work, headers, trace):
    image = (native_work / "stock.i420").read_bytes()
    tables, _ = row.source_tables(work / "src")
    scan = tables[-1]
    addresses, matrices = row.source_weights(headers)
    weights = matrices[addresses[0, 0], 6]
    path = work / "private-i8-macroblocks.txt"
    matched_pixels = sha256()
    counts, mode_coverage = Counter(), Counter()
    observed_addresses = []
    with path.open("x") as output:
        for address in range(240, 480):
            record = trace[address]
            mb_type, transform, qp, _, cbp_luma, _, _, modes = record["header"]
            if not transform:
                continue
            observed_addresses.append(address)
            row.require(mb_type == 0, "unexpected inter or I16 transform in native I8 replay")
            y, x = (16 * part for part in divmod(address, 240))
            row.require(16 <= x < row.WIDTH - 16 and y == 16, "an original I8 block lacks an external edge")
            selected = [(modes >> (4 * index)) & 15 for index in (0, 2, 8, 10)]
            corner = samples(image, x - 1, y - 1)[0]
            left = [samples(image, x - 1, y + v)[0] for v in range(16)]
            print(address, qp, int(row.pack(selected, 4), 16), corner, row.pack(weights, 8),
                  row.pack(samples(image, x, y - 1, 16), 8), row.pack(samples(image, x + 16, y - 1, 8), 8),
                  row.pack(left, 8), file=output)
            coded = {(block, coefficient): level for category, block, coefficient, level in record["levels"]
                     if category == 5}
            for quadrant, mode in enumerate(selected):
                raw = [0] * 64
                for index, position in enumerate(scan):
                    raw[position] = coded.get((quadrant * 4, index), 0)
                row.require(any(raw) == bool(cbp_luma & (1 << quadrant)),
                            "stock coefficients do not match the original luma coded pattern")
                stock, corner_sensitive, right_sensitive, br_sensitive = independent_pixels(
                    image, x, y, quadrant, mode, qp, weights, raw)
                counts["nonzero_source_coefficients"] += sum(bool(level) for level in raw)
                counts["top_left_corner_sensitive_tl_blocks"] += corner_sensitive
                counts["external_top_right_sensitive_tr_blocks"] += right_sensitive
                counts["missing_top_right_sensitive_br_blocks"] += br_sensitive
                mode_coverage[mode] += 1
                matched_pixels.update(bytes(stock))
                print(row.pack(raw, 16), row.pack(stock, 8), file=output)
    row.require(observed_addresses == EXPECTED_ADDRESSES, "source second-row I8 coverage differs")
    return path, {"source_mb_addresses": observed_addresses, "source_luma_mode_counts": dict(sorted(mode_coverage.items())),
                  "matched_luma_sha256": matched_pixels.hexdigest(), **counts}


def stage_controller(work, sealed):
    checked = json.loads(row.PAIR_PIXELS.read_text())["compiled_sources_sha256"]
    row.require(row.digest(sealed) == checked[sealed.name], "exact sealed I8 first-row stage differs")
    source = sealed.read_text().replace("avc_uhd_intra8_left_luma", TOP, 1)
    source = row.replace(source, "    input  logic [127:0] external_left,", """    input  logic [127:0] external_left,
    input  logic external_above_available, external_above_right_available, external_above_left_available,
    input  logic [127:0] external_above,
    input  logic [63:0] external_above_right,
    input  logic [7:0] external_above_left,""")
    source = row.replace(source, "    logic [127:0] saved_left;", """    logic [127:0] saved_left, saved_above, block_top;
    logic [63:0] saved_above_right;
    logic [7:0] saved_above_left;
    logic top_available, top_right_available, saved_top, saved_top_right, saved_top_left;""")
    source = row.replace(source, """    assign left_available = out_index[0] || saved_left_available;
    assign corner_available = out_index[1] && left_available;
    assign block_left = out_index[0] ? left_edges[out_index[1]] : saved_left[64*out_index[1]+:64];
    assign block_corner = out_index[0] ? corner : saved_left[63:56];""", """    avc_uhd_intra8_block_edges edges (
        .block_index(out_index), .above_available(saved_top), .above_right_available(saved_top_right),
        .above_left_available(saved_top_left), .west_available(saved_left_available), .above(saved_above),
        .west(saved_left), .above_right(saved_above_right), .above_left(saved_above_left),
        .internal_above({top_edges[1], top_edges[0]}), .internal_west({left_edges[1], left_edges[0]}),
        .internal_corner(corner), .top_available, .top_right_available, .left_available, .corner_available,
        .top_edge(block_top), .left_edge(block_left), .corner(block_corner)
    );""")
    source = row.replace(source, """        .mode(saved_modes[4*out_index+:4]), .top_available(out_index[1]),
        .top_right_available(out_index == 2'd2), .left_available,
        .corner_available, .top_edge({top_edges[1], top_edges[out_index[0]]}),""", """        .mode(saved_modes[4*out_index+:4]), .top_available,
        .top_right_available, .left_available, .corner_available, .top_edge(block_top),""")
    source = row.replace(source, "                    saved_left <= external_left;", """                    saved_left <= external_left;
                    saved_above <= external_above;
                    saved_above_right <= external_above_right;
                    saved_above_left <= external_above_left;
                    saved_top <= external_above_available;
                    saved_top_right <= external_above_right_available;
                    saved_top_left <= external_above_left_available;""")
    staged = work / f"{TOP}.sv"
    staged.write_text(source)
    return staged


def build(work, verilator):
    source = stage_controller(work, LEFT)
    sources = [source, HERE / "avc_uhd_intra8_block_edges.sv", HERE / f"{TOP}_tb.cpp"]
    sources += [AVC / name for name in ("avc_uhd_inverse_scale.sv", "avc_uhd_reconstruct_block.sv",
                                         "avc_uhd_intra8_predict.sv", "avc_uhd_intra8_reconstruct.sv")]
    env = runpy.run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-j", "2", "--Mdir", work / "obj",
                        "--top-module", TOP, *sources], env=env(verilator), stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=180)
    return work / "obj" / f"V{TOP}", {path.name: row.digest(path) for path in sources}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("work", "native_row_work", "headers", "archive"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--jobs", type=int, default=6)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    pinned = json.loads(row.PICTURE_REFERENCE.read_text())
    stock_image = args.native_row_work / "stock.i420"
    stock_source = args.native_row_work / "au0-native.h264"
    row.require(row.digest(stock_image) == pinned["stock_and_instrumented_i420_sha256"] and
                row.digest(stock_source) == pinned["annexb_sha256"], "expected the pinned original first I picture")
    row.require(row.digest(args.headers) == pinned["trace_headers_sha256"], "expected the original PPS trace")
    row.MB_COLUMNS = 480
    reference, traced_digest, instrumented = row.probe_row(args.archive, work, args.jobs, stock_source.resolve())
    private, expected = vectors(work, args.native_row_work, args.headers, reference)
    rtl, compiled = build(work, Path(shutil.which(args.verilator) or args.verilator).absolute())
    observed = []
    for gap in (0, 3):
        result = subprocess.check_output([rtl, private, str(gap)], text=True, timeout=30)
        (work / f"gaps-{gap}.log").write_text(result)
        mbs, blocks, pixels = map(int, result.split())
        row.require((mbs, blocks, pixels) == (16, 64, 4096), "incomplete actual-source two-edge I8 RTL")
        observed.append({"gap_cycles": gap, "macroblocks": mbs, "blocks": blocks, "stock_luma_pixels": pixels})
    receipt = {"scope": "Actual second-row Sony Intra8 pixels with external source edges and causal RTL internal edges",
               "physical_hardware": False, "continuous_cabac_rtl": False, "source_row_y": 1,
               "pinned_source_ffmpeg_picture_sha256": pinned["stock_and_instrumented_i420_sha256"],
               "pinned_source_annexb_sha256": pinned["annexb_sha256"], "source_trace_headers_sha256": row.digest(args.headers),
               "stock_probe_entropy_sha256": traced_digest, "ffmpeg_probe_sources_sha256": instrumented,
               "compiled_sources_sha256": compiled, **expected, "observations": observed}
    path = work / "sony-intra8-two-edges.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n")
    print(path)


if __name__ == "__main__":
    main()
