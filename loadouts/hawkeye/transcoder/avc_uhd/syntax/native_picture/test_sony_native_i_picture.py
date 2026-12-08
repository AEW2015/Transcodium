#!/usr/bin/env python3
"""Decode all eight original Sony AU 0 slices in one live RTL instance."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / name) for name in ("native_row_i8", "native_first_slice")]
import test_sony_native_live_i8 as live
import test_sony_native_first_slice as single
from stage_sony_picture import driver, wiring
from verify_sony_first_i_picture import TRACE_ROW, first_picture_trace, parse_headers

row = live.row
MB_COLS, MB_ROWS = 240, 135
FIRST_SLICE = HERE.parent / "native_first_slice/sony-native-first-slice.json"


def exact_software_trace(entropy, headers, manifest, picture):
    slices, counts = first_picture_trace(entropy, parse_headers(headers.read_text(), manifest)[0])
    row.require(slices == picture["slices"] and counts == picture["macroblock_types"],
                "independent FFmpeg trace differs from the sealed picture reference")
    grouped = defaultdict(list)
    for match in TRACE_ROW.finditer(entropy.read_text()):
        grouped[match[1]].append(tuple(map(int, match.groups()[1:])))
    return next(iter(grouped.values()))


def sealed_slice_starts(args):
    row.source_syntax(args)
    seams = json.loads(args.seams.read_text())
    takes = [entry.split() for entry in args.syntax.read_text().splitlines()]
    return [(record, int(entry[3]), int(entry[10]), bytes.fromhex(entry[11]))
            for record, entry in zip(seams, takes, strict=True) if record["au"] == 0]


def vectors(args, work, manifest, pinned, source_trace, original=None):
    if original is None:
        original = sealed_slice_starts(args)
    row.require(len(original) == len(pinned["slices"]) == 8, "expected the eight original I-slice starts")
    tables, _ = row.source_tables(work / "src")
    rom = [int(value, 16) for value in re.findall(r"17'h([0-9a-f]{5})", row.TABLE.read_text())]
    arithmetic = runpy.run_path(str(row.REFERENCE))
    image = (args.picture_reference_work / "stock.i420").read_bytes()
    by_address, matrices = row.source_weights(args.headers)
    qps = row.pps_offsets(args.headers)
    saved_lists = row.expected_from_trace(args.headers)
    initial_slice = json.loads(FIRST_SLICE.read_text())
    path = work / "private-picture-vectors.txt"
    proven_slices = []
    with path.open("x") as output:
        for (record, initial, cabac_start, trace_prefix), expected in zip(original, pinned["slices"], strict=True):
            au, first_mb = record["au"], record["first_mb"]
            row.require(au == 0 and first_mb == expected["first_mb"] and first_mb % MB_COLS == 0,
                        "unexpected original source slice order or geometry")
            pps = by_address[au, first_mb]
            luma_weights = sorted((pos, weight) for category, _, pos, weight in saved_lists[pps][2] if category == 0)
            row.require([position for position, _ in luma_weights] == list(range(16)), "missing 4x4 luma scaling list")
            weights = [row.pack([weight for _, weight in luma_weights], 8)]
            weights.extend(row.pack(matrices[pps, index], 8) for index in (6, 1, 2))
            blob = row.original_nal(args.fixture, manifest, record)
            row.require(blob.startswith(trace_prefix) and cabac_start <= len(trace_prefix),
                        "original source slice CABAC offset metadata differs")
            decoder = row.Cabac(blob[cabac_start:], record["slice_qpy"], rom, arithmetic)
            decoder.trace.events = single.IgnoreEvents()
            row.require(decoder.initial == initial, "wrong original arithmetic initialization")
            print(0, first_mb, record["slice_qpy"], decoder.initial, len(trace_prefix), cabac_start, *qps[pps],
                  *weights, blob.hex(), expected["macroblocks"], file=output)

            above, previous, types = [None] * MB_COLS, None, Counter()
            source_pixels = sha256()
            for offset in range(expected["macroblocks"]):
                address = first_mb + offset
                x, local_row = offset % MB_COLS, offset // MB_COLS
                left = previous if x else None
                if local_row == 0:
                    mb = row.syntax(decoder, left)
                    _, mb["coded"] = row.residual(decoder, mb, left, tables)
                else:
                    mb = live.source_second_row.syntax(decoder, previous, left, above[x])
                    _, mb["coded"] = live.source_second_row.residual(decoder, mb, left, above[x], tables)
                if offset == 0:
                    row.require(mb["cabac"] == (record["cabac_bits_consumed"], record["cod_range"], record["cod_offset"]),
                                f"first native syntax boundary differs for slice {first_mb}")
                terminate = decoder.terminate()
                transform = 8 if mb["tx8"] else 16
                row.require(source_trace[address] == (address, first_mb, transform, terminate, 0),
                            f"independent source type/terminate oracle differs at original MB {address}")
                patch = live.frame_mb(image, x, address // MB_COLS)
                source_pixels.update(patch)
                print(mb["tx8"], *decoder.position(), patch.hex(), file=output)
                types[transform] += 1
                above[x], previous = mb, mb
            bits, rng, arithmetic_offset = decoder.position()
            row.require((types[16], types[8]) == (expected["intra16"], expected["intra8"]) and terminate,
                        f"coverage or actual asserted terminate differs for original slice {first_mb}")
            observed = {**expected, "ending_cabac_bits": bits, "ending_range": rng, "ending_offset": arithmetic_offset,
                        "picked_source_terminate_bin": terminate, "diagnostic_counter_wraps": bits // 65536,
                        "rbsp_bytes": len(blob), "rbsp_sha256": sha256(blob).hexdigest(),
                        "stock_i420_macroblock_order_sha256": source_pixels.hexdigest()}
            if first_mb == 0:
                row.require((bits, rng, arithmetic_offset, source_pixels.hexdigest()) ==
                            (initial_slice["ending_cabac_bits"], initial_slice["ending_range"],
                             initial_slice["ending_offset"], initial_slice["stock_i420_macroblock_order_sha256"]),
                            "first slice differs from its verified live baseline")
            proven_slices.append(observed)
            print(f"Reference slice {first_mb}–{expected['actual_end_mb']} matched source termination at bit {bits}",
                  flush=True)
    return path, proven_slices


def build(work, verilator, max_macroblocks, jobs=2):
    saved_count, saved_connection = live.COUNT, live.stage_live_i8.connection
    saved_harness = row.stage_row_harness

    def connect(path, count):
        return wiring(saved_connection(path, count))

    def stage_harness(work_path):
        sources = saved_harness(work_path)
        cpp = work_path / f"{row.ROW_TOP}.cpp"
        cpp.write_text(driver(cpp.read_text(), max_macroblocks))
        return sources

    live.COUNT = max_macroblocks
    live.stage_live_i8.connection = connect
    row.stage_row_harness = stage_harness
    try:
        return live.build(work, verilator, jobs=jobs)
    finally:
        live.COUNT, live.stage_live_i8.connection = saved_count, saved_connection
        row.stage_row_harness = saved_harness


def run(binary, private, work, gap, slices, stock_sha):
    log = work / f"gaps-{gap}.log"
    picture = work / f"rtl-gaps-{gap}.i420"
    with log.open("wb") as saved:
        subprocess.run([binary, private, str(gap), picture], stdout=saved, stderr=subprocess.STDOUT,
                       check=True, timeout=600)
    return check_capture(work, gap, slices, stock_sha)


def check_capture(work, gap, slices, stock_sha):
    log = work / f"gaps-{gap}.log"
    picture = work / f"rtl-gaps-{gap}.i420"
    report = [list(map(int, line.split())) for line in log.read_text().splitlines()]
    row.require(len(report) == 9 and report[-1] == [8, MB_COLS * MB_ROWS, row.WIDTH * row.HEIGHT * 3 // 2],
                "the accepted-pixel surface has no complete eight-slice coverage")
    exact = []
    for (first, end, count, cycles), model in zip(report[:-1], slices, strict=True):
        row.require((first, end, count) == (model["first_mb"], model["actual_end_mb"], model["macroblocks"]),
                    "native RTL slice boundaries differ from actual source")
        exact.append({"first_mb": first, "last_mb": end, "macroblocks": count, "cycles_through_last_pixels": cycles})
    frame_hash = row.digest(picture)
    row.require(frame_hash == stock_sha, "assembled complete accepted RTL UHD I420 surface differs from pinned stock")
    return {"gap_cycles": gap, "reconstructed_i420_sha256": frame_hash, "source_asserted_terminate_bins": 8,
            "source_zero_terminate_bins": MB_COLS * MB_ROWS - 8, "matched_macroblocks": report[-1][1],
            "matched_i420_samples": report[-1][2], "slices": exact}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "picture_reference_work", "first_slice_work", "fixture", "headers", "seams", "syntax"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    pinned = json.loads(row.PICTURE_REFERENCE.read_text())
    single_receipt = json.loads(FIRST_SLICE.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    stock = args.picture_reference_work / "stock.i420"
    original_source = args.picture_reference_work / "au0.h264"
    trace = args.picture_reference_work / "entropy.log"
    row.require(row.digest(stock) == pinned["stock_and_instrumented_i420_sha256"] and
                row.digest(original_source) == pinned["annexb_sha256"] and
                row.digest(manifest_path) == pinned["packet_manifest_sha256"] and
                row.digest(args.headers) == pinned["trace_headers_sha256"], "expected pinned source picture inputs")
    source_tree = args.first_slice_work / "src"
    row.require(row.digest(source_tree / "libavcodec/h264_cabac.c") == single_receipt["ffmpeg_probe_sources_sha256"]["h264_cabac.c"],
                "expected the pinned FFmpeg first-slice table sources")
    (work / "src").symlink_to(source_tree.resolve(), target_is_directory=True)
    software_trace = exact_software_trace(trace, args.headers, manifest, pinned)
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    with ThreadPoolExecutor(max_workers=2) as tasks:
        compile_job = tasks.submit(build, work, verilator, max(entry["macroblocks"] for entry in pinned["slices"]))
        private, slices = vectors(args, work, manifest, pinned, software_trace)
        binary, compiled = compile_job.result()
        jobs = [tasks.submit(run, binary, private, work, gap, slices, pinned["stock_and_instrumented_i420_sha256"])
                for gap in (0, 3)]
        observations = [task.result() for task in jobs]
    receipt = {"scope": "Complete native first Sony AU0 UHD I420 picture across all eight actual I slices",
               "physical_hardware": False, "single_rtl_instance_per_picture": True, "global_reset_between_slices": False,
               "stock_pixels_fed_to_rtl": False, "source_native_access_unit": 0, "source_native_pts": pinned["native_pts"],
               "width": row.WIDTH, "height": row.HEIGHT, "source_sha256": pinned["source_sha256"],
               "source_packet_manifest_sha256": row.digest(manifest_path),
               "first_slice_receipt_sha256": row.digest(FIRST_SLICE), "independent_picture_receipt_sha256": row.digest(row.PICTURE_REFERENCE),
               "stock_i420_sha256": pinned["stock_and_instrumented_i420_sha256"], "rtl_sources_sha256": compiled,
               "native_slice_boundaries": slices, "observations": observations}
    destination = work / "sony-native-i-picture.json"
    destination.write_text(json.dumps(receipt, indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
