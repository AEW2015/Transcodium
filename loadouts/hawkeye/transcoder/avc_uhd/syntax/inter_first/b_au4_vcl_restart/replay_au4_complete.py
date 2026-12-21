#!/usr/bin/env python3
"""Decode all eight unchanged original Sony AU4 slices through one RTL instance."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

from probe_au4_vcl3 import probe
from replay_au4_packed_reference import HERE, MB_TAGS, build, change, digest, require, verified_inputs
from replay_au4_packed_schedules import RECON, SPARSE_CHROMA, WIDE_SCHEDULES, sparse_top
from replay_au4_vcl3_sparse import append_vectors, first
from replay_au4_vcl5_through_next_row import capture_intra
from replay_au4_vcl6_complete import inter_source
from replay_au4_vcl7_complete import INTRA, MOTION, RESULT as PRIOR_RESULT, SECOND_INTRA, driver as seven_driver, raster as seven_raster
from stage_au4_vcl4_l0_grid import ADMISSION, ENTROPY
from stage_au4_vcl7_l1_direct import entropy, motion


START, LAST = 28320, 32399
RESULT = "sony-b-au4-complete-rtl.json"


def driver(source):
    source = seven_driver(source)
    source = change(source, "seventh_vcl_start = 24240, seventh_vcl_end = 28319;",
                    f"seventh_vcl_start = 24240, eighth_vcl_start = {START}, eighth_vcl_end = {LAST};")
    source = change(source, "address == seventh_vcl_start; }", "address == seventh_vcl_start || address == eighth_vcl_start; }")
    source = change(source, "sample.x <= seventh_vcl_end", "sample.x <= eighth_vcl_end")
    source = change(source, "sample.x + 1 == seventh_vcl_start || sample.x == native_last);",
                    "sample.x + 1 == seventh_vcl_start || sample.x + 1 == eighth_vcl_start || sample.x == native_last);")
    source = change(source, 'count == seventh_vcl_end + 1, "expected seven complete original AU4 VCLs"',
                    'count == eighth_vcl_end + 1, "expected eight complete original AU4 VCLs"')
    source = change(source, "        const auto candidate = std::find_if(",
                    "        if (address == eighth_vcl_start) std::cout << \"PACKED_SEVENTH_CYCLES \" << dut.cycles() << '\\n';\n"
                    "        const auto candidate = std::find_if(")
    return change(source, "address + 1 != seventh_vcl_start && address + 1 < count)",
                  "address + 1 != seventh_vcl_start && address + 1 != eighth_vcl_start && address + 1 < count)")


def raster(source):
    return change(seven_raster(source), "rows_y = 1888, rows_c = 944", "rows_y = 2160, rows_c = 1080")


def planar_sha256(path):
    blocks = path.read_bytes()
    width, height = 3840, 2160
    y_size = width * height
    require(len(blocks) == (LAST + 1) * 384 == y_size * 3 // 2, "full native AU4 I420 byte count differs")
    planar = bytearray(len(blocks))
    planes = ((0, width, 16, 0), (y_size, width // 2, 8, 256), (y_size * 5 // 4, width // 2, 8, 320))
    for address in range(LAST + 1):
        x, y = address % 240, address // 240
        for base, stride, block, plane_offset in planes:
            offset = address * 384 + plane_offset
            for row in range(block):
                src = offset + row * block
                dst = base + (y * block + row) * stride + x * block
                planar[dst:dst + block] = blocks[src:src + block]
    return sha256(planar).hexdigest()


def verify_source(records, header):
    syntax = sha256()
    inter4 = []
    for key, record in records.items():
        address = int(key)
        mb, = record["NEXT_MB"]
        grid = record["NEXT_GRID"]
        phases = {phase: values for phase, *values in record["CABAC"]}
        require(len(grid) == 16 and all(cell[0] == 0 and cell[2:4] == [0, 65536] for cell in grid) and
                not mb[6] and phases["terminate"][3] == (address == LAST), f"unexpected VCL8 mode or terminate at MB{address}")
        syntax.update(json.dumps([address, mb, grid, record.get("SLICE_SUB", []), phases], separators=(",", ":")).encode() + b"\n")
        if mb[7] & 15 and not mb[8]:
            inter4.append(address)
    require(syntax.hexdigest() == header["cabac_and_reference_trace_sha256"] and
            len(inter4) == header["mode_counts"]["coded_inter4_luma"] and [LAST, *phases["terminate"]] == header["native_positive_terminate"],
            "complete original VCL8 source seal differs")
    print(f"source: {len(records):,} original VCL8 L0 macroblocks, {len(inter4)} inter4, exact sealed trace", flush=True)
    return inter4


def replay(args, model, schedule, previous, stock, stock_planar, expected, inter4, header, intra):
    name, syntax, prediction, reference, ordered = schedule
    out = args.output / name
    out.mkdir(mode=0o700)
    log, capture = out / "model.log", out / "decoded-au4-full-macroblocks.i420"
    resources = out / "resources.txt"
    with log.open("xb") as stream:
        result = subprocess.run(["/usr/bin/time", "-f", "seconds=%e maxrss_kib=%M", "-o", resources, model,
                                 args.au0, args.au3, str(syntax), args.output / "private-vectors.txt", args.output / "private-colocated.txt",
                                 str(LAST + 1), capture, str(prediction), str(reference), str(int(ordered)), *intra],
                                cwd=out, stdout=stream, stderr=subprocess.STDOUT, timeout=1500)
    lines = log.read_bytes().splitlines()
    require(result.returncode == 0, lines[-1].decode() if lines else "full same-instance AU4 model failed")
    older = args.vcl7 / name
    sealed_log, sealed_capture = older / log.name, older / "decoded-through-vcl7-macroblocks.i420"
    prior_motion = (older / "au4-raster-direct.log").read_bytes()
    actual_motion = (out / "au4-raster-direct.log").read_bytes()
    require(digest(sealed_log) == previous["verilator_log_sha256"] and digest(sealed_capture) == previous["joined_i420_sha256"] and
            lines[:len(prefix := sealed_log.read_bytes().splitlines()[:-2])] == prefix and actual_motion.startswith(prior_motion),
            "VCL8 changed an earlier source, Direct or same-instance cycle transcript")
    with capture.open("rb") as stream:
        require(sha256(stream.read(sealed_capture.stat().st_size)).hexdigest() == previous["joined_i420_sha256"],
                "VCL8 changed earlier seven-slice reconstruction")
    require(digest(capture) == digest(stock) and planar_sha256(capture) == stock_planar,
            "full AU4 differs from independent stock in macroblock or standard planar order")
    motion_path = out / "vcl8-direct.log"
    motion_path.write_bytes(actual_motion[len(prior_motion):])
    typed_candidates = first.check_neighbors(motion_path, expected[240:])
    suffix = [fields for line in lines[len(prefix):] if (fields := line.split())]
    coded4 = [list(map(int, fields[1:])) for fields in suffix if fields[0] == b"INTER4"]
    reads = [int(fields[6]) for fields in suffix if fields[0] in MB_TAGS]
    exact_start, = [list(map(int, fields[1:])) for fields in suffix if fields[0] == b"VCL_START"]
    boundary, = [int(fields[1]) for fields in suffix if fields[0] == b"PACKED_SEVENTH_CYCLES"]
    peak, = [int(fields[1]) for fields in suffix if fields[0] == b"PACKED_PEAK_CREDITS"]
    stops = [list(map(int, line.split()[1:])) for line in lines if line.startswith(b"VCL_END ")]
    _, count, total = lines[-1].decode().split()
    require(int(count) == LAST + 1 and boundary == previous["total_cycles"] and len(reads) == LAST - START + 1 and
            exact_start == [START, 0, 0, 9, 510, header["initial_cabac_offset"]] and len(stops) == 8 and
            stops[-1] == [*header["native_positive_terminate"], header["cabac_payload_bytes"]] and
            peak == (4 if ordered else 1), "full AU4 restart, final positive termination or coverage differs")
    require([item[0] for item in coded4] == inter4 and all(item[1] == 26 for item in coded4), "original final-slice inter4 changed")
    eight = int(total) - boundary
    print(f"{name}: VCL8 {eight:,} cycles; complete AU4 {int(total):,}; both stock I420 orders match", flush=True)
    return {"cycles_through_vcl7": boundary, "vcl8_cycles": eight, "full_au4_serial_cycles": int(total),
            "vcl8_restart": exact_start, "vcl8_raster_direct_candidates": typed_candidates,
            "vcl8_inter4_retired_macroblocks": len(coded4), "vcl8_aligned_reference_beats": sum(reads),
            "peak_reference_credits": peak, "positive_terminations": stops, "joined_macroblock_order_i420_sha256": digest(capture),
            "standard_planar_i420_sha256": stock_planar, "verilator_log_sha256": digest(log),
            "resources": resources.read_text().strip()}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "oracle", "donor", "au0", "au3", "output", "reference", "fixture", "headers", "sparse_workers",
                 "vcl5", "vcl7_oracle", "vcl7"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    control, _, donor = verified_inputs(args)
    prior_path = HERE / PRIOR_RESULT
    previous, native = (json.loads(path.read_text()) for path in (prior_path, probe.SOURCE))
    source = native["pictures"][0]
    header = source["slices"][7]
    stock_planar = source["stock_i420_sha256"]
    intra = (args.vcl5 / "private-intra-16327.txt", *(args.vcl7_oracle / f"private-intra-{mb}.txt" for mb in (INTRA, SECOND_INTRA)))
    require(all(digest(path) == previous["intra_vector_sha256"][str(mb)]
                for path, mb in zip(intra, (16327, INTRA, SECOND_INTRA), strict=True)), "sealed original intra fixtures changed")
    workers = tuple(args.sparse_workers / name for name in (RECON, SPARSE_CHROMA))
    require(all(digest(path) == previous["compiled_sources_sha256"][path.name] for path in workers), "sealed sparse worker changed")
    args.output.mkdir(mode=0o700)
    records, taps, stock = inter_source(args, native, START, LAST)
    inter4 = verify_source(records, header)
    with stock.open("rb") as stream:
        require(sha256(stream.read(previous["stock_macroblock_order_i420_bytes"])).hexdigest() == previous["stock_macroblock_order_i420_sha256"],
                "new stock reference changed its already proved seven-slice prefix")
    require(planar_sha256(stock) == stock_planar, "stock oracle macroblock reorder differs from original FFmpeg planar hash")
    for name, key in (("private-vectors.txt", "joined_inter_input_sha256"), ("private-colocated.txt", "joined_colocated_input_sha256")):
        path = args.vcl7 / name
        require(digest(path) == previous[key], f"sealed input vectors changed at {name}")
        shutil.copyfile(path, args.output / name)
    expected = append_vectors(args, header, records, args.output / "private-vectors.txt", args.output / "private-colocated.txt",
                              START, LAST, complete_slice=True)
    model, compiled = build(args, control, donor, driver=driver, top=sparse_top, raster=raster,
                            extra_sources=(*workers, HERE / ADMISSION),
                            source_overrides=((ENTROPY, entropy), (MOTION, motion), ("b_intra_predict.inc", capture_intra)))
    require(all(value == previous["compiled_sources_sha256"][key] for key, value in compiled.items()
                if key not in {"au4_vcl_raster.inc", "sony_b_intra_tb.cpp"}), "complete AU4 changed previous VCL7 RTL")
    result = {"schema": "hawkeye-sony-au4-original-full-picture-rtl-v1", "source_au": 4, "original_vcls": 8,
              "full_original_macroblocks": LAST + 1, "physical": False, "continuous_clip": False, "prior_vcl7_receipt_sha256": digest(prior_path),
              "vcl8_native_span": [START, LAST], "vcl8_cabac_payload_sha256": header["cabac_payload_sha256"],
              "vcl8_cabac_and_reference_trace_sha256": header["cabac_and_reference_trace_sha256"], "vcl8_source_taps_sha256": taps,
              "stock_i420_dimensions": [3840, 2160], "full_stock_i420_bytes": stock.stat().st_size,
              "stock_macroblock_order_i420_sha256": digest(stock), "stock_standard_planar_i420_sha256": stock_planar,
              "joined_inter_input_sha256": digest(args.output / "private-vectors.txt"),
              "joined_colocated_input_sha256": digest(args.output / "private-colocated.txt"),
              "compiled_sources_sha256": compiled, "build_resources": (args.output / "rtl-build-resources.txt").read_text().strip(),
              "results": {}}
    for schedule in (WIDE_SCHEDULES[0], WIDE_SCHEDULES[-1]):
        name = schedule[0]
        result["results"][name] = replay(args, model, schedule, previous["results"][name], stock, stock_planar,
                                         expected, inter4, header, intra)
        (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
