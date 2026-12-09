#!/usr/bin/env python3
"""Finish the original Sony AU4 VCL4 in the sealed sparse four-pixel replay."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

from probe_au4_vcl3 import EXTENSION, REPORT, VCL2_START, VCL2_LAST, audit, probe
from replay_au4_packed_reference import HERE, MB_TAGS, build, change, digest, require, verified_inputs
from replay_au4_packed_schedules import RECON, SPARSE_CHROMA, WIDE_SCHEDULES, sparse_top
from replay_au4_vcl3_sparse import RESULT as VCL3_NAME, append_vectors, first, l0_grid_motion
from replay_au4_vcl4_l0_grid import RESULT as PREFIX_NAME
from stage_au4_vcl4_l0_grid import ADMISSION, ENTROPY, START, driver as prefix_driver, entropy, raster as prefix_raster


LAST = 16079
GRIDS = [13806, 14529, 14794, 14984, 15033, 15230, 15275, 15523]
RESULT = "sony-b-au4-vcl4-complete-rtl.json"
PREFIX = HERE / PREFIX_NAME


def driver(source):
    source = prefix_driver(source)
    source = change(source, "constexpr unsigned first_l0_grid = 13806;", "constexpr unsigned fourth_vcl_end = 16079;")
    source = change(source, "sample.x <= first_l0_grid && (sample.direction == 1 || sample.direction == 4 || (sample.direction == 5 && sample.split_8x8 && sample.x == native_last))",
                    "sample.x <= fourth_vcl_end && (sample.direction == 1 || sample.direction == 4 || (sample.direction == 5 && sample.split_8x8))")
    source = change(source, "sample.x + 1 == fourth_vcl_start);", "sample.x + 1 == fourth_vcl_start || sample.x == native_last);")
    source = change(source, 'count == first_l0_grid + 1, "expected the original VCL4 prefix through the first L0 grid"',
                    'count == fourth_vcl_end + 1, "expected four complete original AU4 VCLs"')
    return change(source, "address + 1 != fourth_vcl_start)", "address + 1 != fourth_vcl_start && address + 1 < count)")


def raster(source):
    return change(prefix_raster(source), "rows_y = 928, rows_c = 464", "rows_y = 1072, rows_c = 536")


def tap_source(args, prefix):
    source = args.output / "src"
    shutil.copytree(args.oracle / "src", source)
    coord = audit.au2.ADDRESS
    old = f"(sl->poc_lsb == 1 && {coord} >= {VCL2_START} && {coord} <= {VCL2_LAST})"
    new = f"(sl->poc_lsb == 1 && {coord} >= {START} && {coord} <= {LAST})"
    hashes = {}
    for name, expected in json.loads((HERE / REPORT).read_text())["source_taps_sha256"].items():
        path = source / "libavcodec" / name
        require(digest(path) == expected, f"pinned VCL2 FFmpeg tap changed at {name}")
        text = path.read_text()
        require(old in text, f"sealed FFmpeg trace guard missing in {name}")
        path.write_text(text.replace(old, new))
        hashes[name] = digest(path)
    audit.au2.BASE.command(["make", "-j1"], source, args.output / "ffmpeg-build.log")
    log = args.output / "private-full-vcl4.log"
    audit.au2.BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                            "-f", "h264", "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], args.output, log)
    return probe.details(log)[4], hashes


def checked_source(args, native, header, previous):
    prefix = args.reference / "private-original-au0-through-au5.h264"
    manifest_path = args.fixture / "packet_manifest.json"
    ffmpeg = shutil.which(args.ffmpeg)
    require(ffmpeg is not None and digest(Path(ffmpeg)) == json.loads(EXTENSION.read_text())["stock_ffmpeg_sha256"] and
            digest(prefix) == native["original_six_access_units_sha256"] and digest(manifest_path) == native["packet_manifest_sha256"],
            "expected unchanged original six-AU prefix, stock FFmpeg and packet manifest")
    records, hashes = tap_source(args, prefix)
    require(list(records) == list(range(START, LAST + 1)), "incomplete original full VCL4 trace")
    frame = probe.stock(ffmpeg, prefix, json.loads(manifest_path.read_text()), native)[4]
    stock = audit.au2.macroblocks(frame, 0, LAST)
    syntax = sha256()
    grids, inter4 = [], []
    for address, record in records.items():
        require(tuple(bytes.fromhex(value) for _, value in sorted(record["RECON"])) == stock[address],
                f"instrumented and stock reconstruction differ at MB{address}")
        mb, = record["NEXT_MB"]
        grid = record["NEXT_GRID"]
        steps = {name: values for name, *values in record["CABAC"]}
        subparts = record.get("SLICE_SUB", [])
        require(not mb[2] and len(grid) == 16 and all(cell[0] == 0 and cell[2:4] == [0, 65536] for cell in grid) and
                steps["terminate"][3] == (address == LAST), f"unexpected source motion or terminate topology at MB{address}")
        syntax.update(json.dumps([address, mb, grid, subparts, steps], separators=(",", ":")).encode() + b"\n")
        if mb[6]:
            grids.append([address, 12, len(record["MVD_CONTEXT"]), 0x2115, *(value for part in l0_grid_motion(record) for value in part[2:])])
        if mb[7] & 15 and not mb[8]:
            inter4.append(address)
    require(syntax.hexdigest() == header["cabac_and_reference_trace_sha256"] and
            [item[0] for item in grids] == GRIDS and len(inter4) == header["mode_counts"]["coded_inter4_luma"] and
            [LAST, *steps["terminate"]] == header["native_positive_terminate"], "full VCL4 syntax, motion or terminate seal differs")
    stock_path = args.output / "private-full-vcl4-stock-macroblocks.i420"
    with stock_path.open("xb") as output:
        for planes in stock:
            output.write(b"".join(planes))
    with stock_path.open("rb") as stream:
        prefix_hash = sha256(stream.read(previous["stock_macroblock_prefix_i420_bytes"])).hexdigest()
    require(prefix_hash == previous["stock_macroblock_prefix_i420_sha256"], "extended stock raster changed the sealed prefix")
    details = sha256(json.dumps(records, separators=(",", ":")).encode()).hexdigest()
    return {str(address): case for address, case in records.items()}, digest(stock_path), hashes, details, grids, inter4


def run(args, model, schedule, previous, header, stock_sha, expected, grids, inter4):
    name, syntax, prediction, reference, ordered = schedule
    out = args.output / name
    out.mkdir(mode=0o700)
    log, raw = out / "model.log", out / "decoded-through-vcl4-macroblocks.i420"
    resources = out / "resources.txt"
    with log.open("xb") as stream:
        result = subprocess.run(["/usr/bin/time", "-f", "seconds=%e maxrss_kib=%M", "-o", resources, model, args.au0,
                                 args.au3, str(syntax), args.output / "private-vectors.txt", args.output / "private-colocated.txt",
                                 str(LAST + 1), raw, str(prediction), str(reference), str(int(ordered))],
                                cwd=out, stdout=stream, stderr=subprocess.STDOUT, timeout=1500)
    lines = log.read_bytes().splitlines()
    require(result.returncode == 0, lines[-1].decode() if lines else f"model failed with status {result.returncode}")
    prior_log = args.joined_prefix / name / log.name
    prior_image = prior_log.parent / "decoded-through-mb13806-macroblocks.i420"
    old_motion = prior_log.parent / "au4-raster-direct.log"
    motion = out / old_motion.name
    require(digest(prior_log) == previous["verilator_log_sha256"] and digest(prior_image) == previous["decoded_prefix_sha256"] and
            lines[:len(prefix := prior_log.read_bytes().splitlines()[:-2])] == prefix and
            motion.read_bytes().startswith(old_motion.read_bytes()), "extended replay changed sealed VCL1–3 or VCL4 prefix")
    old_size = prior_image.stat().st_size
    with raw.open("rb") as stream:
        require(sha256(stream.read(old_size)).hexdigest() == previous["decoded_prefix_sha256"],
                "extended raster changed the sealed decode prefix")
    vcl3_motion = args.vcl3 / name / motion.name
    additional_motion = out / "vcl4-direct.log"
    require(motion.read_bytes().startswith(vcl3_motion.read_bytes()), "VCL4 changed earlier spatial Direct")
    additional_motion.write_bytes(motion.read_bytes()[vcl3_motion.stat().st_size:])
    direct = first.check_neighbors(additional_motion, expected[240:])
    require(digest(raw) == stock_sha and raw.stat().st_size == (LAST + 1) * 384,
            "complete joined AU4 VCL4 macroblock raster differs from stock")
    _, count, total = lines[-1].decode().split()
    vcl3, = [int(line.split()[1]) for line in lines if line.startswith(b"PACKED_THIRD_CYCLES ")]
    peak, = [int(line.split()[1]) for line in lines if line.startswith(b"PACKED_PEAK_CREDITS ")]
    coded_grid = [list(map(int, line.split()[1:])) for line in lines if line.startswith(b"L0_GRID ")]
    coded4 = [list(map(int, line.split()[1:])) for line in lines if line.startswith(b"INTER4 ") and int(line.split()[1]) >= START]
    stops = [list(map(int, line.split()[1:])) for line in lines if line.startswith(b"VCL_END ")]
    reads = [int(fields[6]) for line in lines if (fields := line.split())[0] in MB_TAGS]
    require(int(count) == len(reads) == LAST + 1 and len(stops) == 4 and
            stops[-1] == [*header["native_positive_terminate"], header["cabac_payload_bytes"]] and
            vcl3 == previous["cycles_through_vcl3"] and 1 <= peak <= 4 and (not ordered or peak == 4),
            "end of full original VCL4, prior cycles or reference credits differ")
    require(coded_grid == grids and [item[0] for item in coded4] == inter4 and all(item[1] == 26 for item in coded4),
            "original full VCL4 coded grid or inter4 retirement differs")
    print(f"{name}: VCL4 {int(total) - vcl3:,} cycles; first four slices {int(total):,}", flush=True)
    return {"cycles_through_vcl3": vcl3, "vcl4_cycles": int(total) - vcl3, "total_cycles": int(total),
            "cycles_after_mb13806": int(total) - previous["total_cycles"], "vcl4_raster_direct_candidates": direct,
            "vcl4_aligned_32_byte_reference_beats": sum(reads[START:]), "peak_reference_credits": peak,
            "vcl4_positive_termination": stops[-1], "vcl4_l0_grid_commits_and_motion": coded_grid,
            "vcl4_inter4_retired_macroblocks": len(coded4), "decoded_i420_sha256": digest(raw),
            "vcl4_direct_log_sha256": digest(additional_motion), "verilator_log_sha256": digest(log),
            "resources": resources.read_text().strip()}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "oracle", "donor", "au0", "au3", "output", "reference", "fixture", "headers", "vcl3",
                 "sparse_workers", "joined_prefix"):
        parser.add_argument(name, type=lambda argument: Path(argument).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    control, _, donor = verified_inputs(args)
    vcl3, previous, native = (json.loads(path.read_text()) for path in (HERE / VCL3_NAME, PREFIX, probe.SOURCE))
    header = native["pictures"][0]["slices"][3]
    workers = tuple(args.sparse_workers / name for name in (RECON, SPARSE_CHROMA))
    require(all(digest(path) == previous["compiled_sources_sha256"][path.name] for path in workers), "sealed sparse workers changed")
    args.output.mkdir(mode=0o700)
    records, stock_sha, taps, details, grids, inter4 = checked_source(args, native, header, previous)
    for name, key, destination in (("private-au4-vcl1-vcl2-vcl3-vectors.txt", "input_vectors_sha256", "private-vectors.txt"),
                                   ("private-au3-colocated-vcl1-vcl2-vcl3.txt", "colocated_vectors_sha256", "private-colocated.txt")):
        path = args.vcl3 / name
        require(digest(path) == vcl3[key], f"sealed original three-VCL vectors changed at {name}")
        shutil.copyfile(path, args.output / destination)
    expected = append_vectors(args, header, records, args.output / "private-vectors.txt", args.output / "private-colocated.txt",
                              START, LAST, complete_slice=True, l0_grid=True)
    model, compiled = build(args, control, donor, driver=driver, top=sparse_top, raster=raster,
                            extra_sources=(*workers, HERE / ADMISSION), source_overrides=((ENTROPY, entropy),))
    require(all(value == previous["compiled_sources_sha256"][key] for key, value in compiled.items()
                if key not in {"au4_vcl_raster.inc", "sony_b_intra_tb.cpp"}), "full VCL4 changed a sealed RTL source")
    report = {"schema": "hawkeye-sony-au4-vcl4-complete-sparse-rtl-v1", "physical": False, "original_au": 4,
              "vcl_number": 4, "vcl4_macroblock_span": [START, LAST], "prior_vcl3_receipt_sha256": digest(HERE / VCL3_NAME),
              "prior_joined_prefix_receipt_sha256": digest(PREFIX), "original_cabac_payload_sha256": header["cabac_payload_sha256"],
              "original_cabac_and_reference_trace_sha256": header["cabac_and_reference_trace_sha256"],
              "vcl4_source_trace_details_sha256": details, "vcl4_ffmpeg_source_taps_sha256": taps,
              "stock_macroblock_order_i420_sha256": stock_sha, "stock_macroblock_order_i420_bytes": (LAST + 1) * 384,
              "stock_region_dimensions": [3840, 1072], "compiled_sources_sha256": compiled,
              "rtl_build_resources": (args.output / "rtl-build-resources.txt").read_text().strip(), "results": {}}
    for schedule in (WIDE_SCHEDULES[0], WIDE_SCHEDULES[-1]):
        name = schedule[0]
        report["results"][name] = run(args, model, schedule, previous["results"][name], header, stock_sha, expected, grids, inter4)
        (args.output / RESULT).write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
