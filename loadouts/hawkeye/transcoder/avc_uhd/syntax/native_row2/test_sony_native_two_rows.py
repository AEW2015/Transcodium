#!/usr/bin/env python3
"""Verify two complete native Sony I-slice rows and their picture-edge neighbors."""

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
sys.path.insert(0, str(HERE.parent / "native_row_i8"))
import test_sony_native_live_i8 as live

row = live.row
WIDTH_MB = 240
COUNT = 480
BASELINE = HERE.parent / "native_row_i8/sony-native-live-i8.json"


def reference_vectors(args, work, manifest, stock, trace, baseline):
    row.require(len(trace) == COUNT, "expected both original source rows in the pinned FFmpeg trace")
    path, _ = live.expected_vectors(args, work, stock, manifest, trace)
    source = json.loads(args.seams.read_text())[0]
    original = row.original_nal(args.fixture, manifest, source)
    header = args.syntax.read_text().splitlines()[0].split()
    tables, _ = row.source_tables(work / "src")
    rom = [int(value, 16) for value in re.findall(r"17'h([0-9a-f]{5})", row.TABLE.read_text())]
    reader = row.Cabac(original[int(header[10]):], source["slice_qpy"], rom, runpy.run_path(str(row.REFERENCE)))
    above = []
    preceding = None
    row_hash = sha256()
    last_mb = None
    states = Counter()
    previous_checkpoint = None
    image = stock.read_bytes()

    with path.open("a") as output:
        for address in range(COUNT):
            if address < WIDTH_MB:
                mb = row.syntax(reader, preceding)
                _, mb["coded"] = row.residual(reader, mb, preceding, tables)
                above.append(mb)
                row.require(reader.terminate() == 0, "the source first row must continue")
            else:
                x = address - WIDTH_MB
                left = preceding if x else None
                mb = live.source_second_row.syntax(reader, preceding, left, above[x])
                coefficients, mb["coded"] = live.source_second_row.residual(reader, mb, left, above[x], tables)
                terminal = reader.terminate()
                row.compare_ffmpeg(mb, coefficients, terminal, trace[address], (0, address))
                patch = live.frame_mb(image, x, 1)
                row_hash.update(patch)
                states["intra8" if mb["tx8"] else "intra16"] += 1
                states["source_nonzero_levels"] += len(trace[address]["levels"])
                if address == live.COUNT - 1:
                    checkpoint = baseline["ending_cabac_bits"], baseline["ending_range"], baseline["ending_offset"]
                    row.require(reader.position() == checkpoint, "extended replay changed the pinned MB253 boundary")
                    previous_checkpoint = reader.position()
                if address >= live.COUNT:
                    print(mb["tx8"], *reader.position(), patch.hex(), file=output)
                if address == COUNT - 1:
                    last_mb = {
                        "address": address, "qp": mb["qp"], "previous_qp": preceding["qp"], "qp_delta": mb["delta"],
                        "intra_type": mb["type"], "luma_mode": (mb["type"] - 1) % 4,
                        "chroma_mode": mb["chroma_mode"], "source_terminate_bin": terminal,
                        "stock_i420_samples_sha256": sha256(patch).hexdigest(),
                        "expected_neighbors": {"above_mb": x, "above_left_mb": x - 1,
                                               "left_mb": address - 1, "above_right_available": False},
                    }
            preceding = mb
    row.require(previous_checkpoint is not None and last_mb is not None and states["intra8"] == 16,
                "original second row coverage differs")
    bits, cod_range, offset = reader.position()
    return path, {**states, "second_row_stock_i420_mb_order_sha256": row_hash.hexdigest(),
                  "source_rbsp_sha256": sha256(original).hexdigest(),
                  "last_macroblock": last_mb, "ending_cabac_bits": bits, "ending_range": cod_range,
                  "ending_offset": offset, "diagnostic_bit_counter_wraps": bits // 65536}


def build(work, verilator):
    saved_count = live.COUNT
    stock_connection = live.stage_live_i8.connection

    def verify_connection(path, count):
        source = stock_connection(path, count)
        guards = """
    // Explicitly observe the row-store handshake, including the unused right
    // neighbor at the last macroblock, without driving any reference pixels.
    always_ff @(posedge clk) begin
        if (!rst && neighbor_valid && neighbor_ready) begin
            if (neighbor_top_available != (header_address >= 16'd240))
                $fatal(1, "wrong original top availability, MB %0d", header_address);
            if (neighbor_top_right_available != (header_address >= 16'd240 && header_address != 16'd479))
                $fatal(1, "wrong original upper-right availability, MB %0d", header_address);
            if (neighbor_top_left_available != (header_address > 16'd240))
                $fatal(1, "wrong original upper-left availability, MB %0d", header_address);
            if (!neighbor_top_right_available && neighbor_top_right_pixels != 0)
                $fatal(1, "absent upper-right carries stale pixels, MB %0d", header_address);
            if (!neighbor_top_left_available && neighbor_top_left_pixels != 0)
                $fatal(1, "absent upper-left carries stale pixels, MB %0d", header_address);
        end
    end
"""
        return live.stage_row_cross.change(source, "\nendmodule", guards + "\nendmodule")

    live.COUNT = COUNT
    live.stage_live_i8.connection = verify_connection
    try:
        return live.build(work, verilator)
    finally:
        live.COUNT = saved_count
        live.stage_live_i8.connection = stock_connection


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "native_row_work", "intra8_work", "fixture", "headers", "seams", "syntax"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    pinned = json.loads(live.ROW_RECEIPT.read_text())
    i8 = json.loads(live.INTRA8_RECEIPT.read_text())
    baseline = json.loads(BASELINE.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    row.require(row.digest(manifest_path) == pinned["packet_manifest_sha256"], "source manifest digest differs")
    stock = args.native_row_work / "stock.i420"
    trace = args.intra8_work / "ffmpeg-row-normalized.json"
    row.require(row.digest(stock) == pinned["stock_pinned_full_i_picture_sha256"] and
                row.digest(trace) == i8["stock_probe_entropy_sha256"], "expected sealed stock picture and entropy")
    row.require(row.digest(args.headers) == i8["source_trace_headers_sha256"], "expected original PPS header trace")
    ffmpeg_source = args.intra8_work / "src"
    row.require(row.digest(ffmpeg_source / "libavcodec/h264_cabac.c") == i8["ffmpeg_probe_sources_sha256"]["h264_cabac.c"],
                "expected pinned FFmpeg source probe")
    (work / "src").symlink_to(ffmpeg_source.resolve(), target_is_directory=True)
    vectors, native = reference_vectors(args, work, json.loads(manifest_path.read_text()), stock,
                                        json.loads(trace.read_text()), baseline)
    binary, sources = build(work, Path(shutil.which(args.verilator) or args.verilator).absolute())
    outcomes = []
    for gap in (0, 3):
        report = subprocess.check_output([binary, vectors, str(gap)], text=True, timeout=90)
        (work / f"gaps-{gap}.log").write_text(report)
        runs, macroblocks, samples, minimum, maximum = map(int, report.split())
        row.require((runs, macroblocks, samples) == (1, COUNT, COUNT * 384) and minimum == maximum,
                    "the live decoder did not match both full first rows")
        outcomes.append({"gap_cycles": gap, "matched_macroblocks": macroblocks, "matched_i420_samples": samples,
                         "actual_zero_terminate_bins": macroblocks, "model_cycles_through_last_pixels": maximum})
    receipt = {"scope": "Original Sony first I slice through MB479 with two complete rows of native I420 RTL",
               "physical_hardware": False, "single_native_cabac_start": True, "stock_pixels_fed_to_rtl": False,
               "source_native_au": 0, "source_actual_first_slice_end_mb": pinned["actual_first_slice_end_mb_observed_by_software"],
               "original_first_row_receipt_sha256": row.digest(live.ROW_RECEIPT),
               "original_mb253_receipt_sha256": row.digest(BASELINE),
               "stock_fixture_sha256": row.digest(stock), "stock_entropy_trace_sha256": row.digest(trace),
               "runtime_edge_presence_assertions": True, "compiled_sources_sha256": sources, **native,
               "observations": outcomes}
    path = work / "sony-native-two-rows.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n")
    print(path)


if __name__ == "__main__":
    main()
