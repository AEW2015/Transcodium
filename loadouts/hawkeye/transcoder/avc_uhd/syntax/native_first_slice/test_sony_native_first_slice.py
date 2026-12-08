#!/usr/bin/env python3
"""Reconstruct the first complete original Sony I slice and its asserted terminate bin."""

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
from probe_first_slice import COUNT, probe

row = live.row
WIDTH_MB = 240
TWO_ROWS = HERE.parent / "native_row2/sony-native-two-rows.json"


class IgnoreEvents:
    def append(self, _):
        pass


def verify_original(header, coefficients, actual_end, stock, address):
    row.require(actual_end == stock["end"] == (address == COUNT - 1),
                f"actual arithmetic terminate bin differs at MB {address}")
    # Stock coefficient and syntax comparisons are independent of the terminate query.
    row.compare_ffmpeg(header, coefficients, 0, {**stock, "end": 0}, (0, address))


def make_vectors(args, work, manifest, frame, trace, baseline):
    row.MB_COLUMNS = WIDTH_MB
    path, top_row = row.create_vectors(args, work, manifest, trace[:WIDTH_MB], row.picture_pixels(frame))
    source = json.loads(args.seams.read_text())[0]
    rbsp = row.original_nal(args.fixture, manifest, source)
    row.require(sha256(rbsp).hexdigest() == baseline["source_rbsp_sha256"], "original first slice bytes differ")
    fields = args.syntax.read_text().splitlines()[0].split()
    tables, _ = row.source_tables(work / "src")
    coefficients = [int(value, 16) for value in re.findall(r"17'h([0-9a-f]{5})", row.TABLE.read_text())]
    reader = row.Cabac(rbsp[int(fields[10]):], source["slice_qpy"], coefficients, runpy.run_path(str(row.REFERENCE)))
    reader.trace.events = IgnoreEvents()
    picture = frame.read_bytes()
    above = [None] * WIDTH_MB
    previous = None
    expected_pixels = sha256()
    row_hash = sha256()
    checkpoints = []
    counts = Counter()
    final = None
    with path.open("a") as output:
        for address in range(COUNT):
            y, x = divmod(address, WIDTH_MB)
            left = previous if x else None
            if y == 0:
                mb = row.syntax(reader, left)
                blocks, mb["coded"] = row.residual(reader, mb, left, tables)
            else:
                mb = live.source_second_row.syntax(reader, previous, left, above[x])
                blocks, mb["coded"] = live.source_second_row.residual(reader, mb, left, above[x], tables)
            actual_end = reader.terminate()
            verify_original(mb, blocks, actual_end, trace[address], address)
            stock = live.frame_mb(picture, x, y)
            expected_pixels.update(stock)
            row_hash.update(stock)
            if y:
                print(mb["tx8"], *reader.position(), stock.hex(), file=output)
            above[x] = mb
            previous = mb
            counts["intra8" if mb["tx8"] else "intra16"] += 1
            counts["source_nonzero_coefficients"] += len(trace[address]["levels"])
            if x == WIDTH_MB - 1:
                bits, arithmetic_range, offset = reader.position()
                pixel_digest = row_hash.hexdigest()
                if y == 0:
                    row.require(pixel_digest == top_row["stock_and_rtl_row_i420_mb_order_sha256"],
                                "first row pixel order differs from sealed proof")
                if y == 1:
                    row.require((bits, arithmetic_range, offset, pixel_digest) ==
                                (baseline["ending_cabac_bits"], baseline["ending_range"], baseline["ending_offset"],
                                 baseline["second_row_stock_i420_mb_order_sha256"]),
                                "complete second row differs from its sealed boundary")
                checkpoints.append({"mb": address, "cabac_bits": bits, "range": arithmetic_range, "offset": offset,
                                    "actual_terminate_bin": actual_end, "stock_i420_mb_order_sha256": pixel_digest})
                row_hash = sha256()
            if address == COUNT - 1:
                final = {"address": address, "macroblock_type": mb["type"], "is_intra8": bool(mb["tx8"]),
                         "qp": mb["qp"], "qp_delta": mb["delta"], "chroma_mode": mb["chroma_mode"],
                         "stock_i420_sha256": sha256(stock).hexdigest()}
    row.require(len(checkpoints) == 16 and final is not None, "first slice did not cover exactly 16 rows")
    return path, {**counts, "rows": checkpoints, "final_macroblock": final,
                  "stock_i420_macroblock_order_sha256": expected_pixels.hexdigest(),
                  "ending_cabac_bits": reader.position()[0], "ending_range": reader.position()[1],
                  "ending_offset": reader.position()[2], "diagnostic_bit_counter_wraps": reader.position()[0] // 65536,
                  "actual_source_rbsp_sha256": sha256(rbsp).hexdigest(), "source_rbsp_bytes": len(rbsp)}


def build(work, verilator):
    saved_count, saved_connection = live.COUNT, live.stage_live_i8.connection
    saved_harness = row.stage_row_harness

    def observe_neighbors(path, count):
        source = saved_connection(path, count)
        assertions = """
    always_ff @(posedge clk) begin
        if (!rst && neighbor_valid && neighbor_ready) begin
            if (neighbor_top_available != (header_address >= 16'd240) ||
                neighbor_top_right_available != (header_address >= 16'd240 && (header_address % 16'd240 != 16'd239)) ||
                neighbor_top_left_available != (header_address >= 16'd240 && (header_address % 16'd240 != 0)))
                $fatal(1, "original slice neighbor availability differed at MB %0d", header_address);
            if ((!neighbor_top_right_available && neighbor_top_right_pixels != 0) ||
                (!neighbor_top_left_available && neighbor_top_left_pixels != 0))
                $fatal(1, "unavailable neighbor supplied stale data at MB %0d", header_address);
        end
    end
"""
        return live.stage_row_cross.change(source, "\nendmodule", assertions + "\nendmodule")

    def assert_terminate(work_path):
        sources = saved_harness(work_path)
        cpp = work_path / f"{row.ROW_TOP}.cpp"
        body = cpp.read_text()
        body = live.stage_row_cross.change(body, "3'000'000 + source.rbsp.size()", "55'000'000 + source.rbsp.size()")
        body = live.stage_row_cross.change(
            body, "initialized && retired < source.macroblocks.size() && !dut.mb_terminate_end,",
            "initialized && retired < source.macroblocks.size() &&\n"
            "                        dut.mb_terminate_end == (retired + 1 == source.macroblocks.size()),")
        body = live.stage_row_cross.change(body, "!dut.done_error && !dut.end_of_slice &&",
                                          "!dut.done_error && dut.end_of_slice &&")
        body = live.stage_row_cross.change(body, '"arithmetic state differs at pixel pair retirement");',
                                          '"arithmetic state differs at native MB " + std::to_string(retired - 1));')
        cpp.write_text(body)
        return sources

    live.COUNT = COUNT
    live.stage_live_i8.connection = observe_neighbors
    row.stage_row_harness = assert_terminate
    try:
        return live.build(work, verilator)
    finally:
        live.COUNT, live.stage_live_i8.connection = saved_count, saved_connection
        row.stage_row_harness = saved_harness


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "native_row_work", "fixture", "headers", "seams", "syntax", "archive"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--jobs", type=int, default=6)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    pinned = json.loads(row.PICTURE_REFERENCE.read_text())
    baseline = json.loads(TWO_ROWS.read_text())
    stock = args.native_row_work / "stock.i420"
    source = args.native_row_work / "au0-native.h264"
    manifest_path = args.fixture / "packet_manifest.json"
    row.require(row.digest(stock) == pinned["stock_and_instrumented_i420_sha256"] and
                row.digest(source) == pinned["annexb_sha256"] and
                row.digest(manifest_path) == pinned["packet_manifest_sha256"] and
                row.digest(args.headers) == pinned["trace_headers_sha256"], "expected pinned stock first-picture inputs")
    trace, trace_sha, instrumented = probe(args.archive, work, args.jobs, source)
    vectors, native = make_vectors(args, work, json.loads(manifest_path.read_text()), stock, trace, baseline)
    executable, compiled = build(work, Path(shutil.which(args.verilator) or args.verilator).absolute())
    results = []
    for gap in (0, 3):
        observed = subprocess.check_output([executable, vectors, str(gap)], text=True, timeout=240)
        (work / f"gaps-{gap}.log").write_text(observed)
        runs, mbs, samples, minimum, maximum = map(int, observed.split())
        row.require((runs, mbs, samples) == (1, COUNT, 384*COUNT) and minimum == maximum,
                    "did not compare the complete original first I slice")
        results.append({"gap_cycles": gap, "matched_macroblocks": mbs, "matched_i420_samples": samples,
                        "actual_zero_terminate_bins": mbs - 1, "actual_asserted_terminate_bins": 1,
                        "cycles_through_last_pixels": maximum})
    receipt = {"scope": "Complete actual Sony first I slice from original RBSP through asserted MB3839 terminate",
               "physical_hardware": False, "single_native_cabac_init": True, "stock_pixels_fed_to_rtl": False,
               "source_native_au": 0, "source_native_pts": pinned["native_pts"],
               "original_two_row_receipt_sha256": row.digest(TWO_ROWS),
               "stock_full_i420_sha256": row.digest(stock), "stock_source_entropy_probe_sha256": trace_sha,
               "ffmpeg_probe_sources_sha256": instrumented, "rtl_sources_sha256": compiled, **native,
               "observations": results}
    path = work / "sony-native-first-slice.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n")
    print(path)


if __name__ == "__main__":
    main()
