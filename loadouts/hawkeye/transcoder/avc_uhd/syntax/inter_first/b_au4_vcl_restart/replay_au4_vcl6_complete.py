#!/usr/bin/env python3
"""Finish original Sony AU4 VCL6 in the same sparse decoder as VCLs 1–5."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from probe_au4_vcl3 import EXTENSION, audit, probe
from replay_au4_packed_reference import HERE, MB_TAGS, build, change, digest, require, verified_inputs
from replay_au4_packed_schedules import RECON, SPARSE_CHROMA, WIDE_SCHEDULES, sparse_top
from replay_au4_vcl3_sparse import append_vectors, first
from replay_au4_vcl5_complete import RESULT as OLD_RESULT, driver as five_driver, raster as five_raster
from replay_au4_vcl5_first_intra import tap_source, witness_entropy
from replay_au4_vcl5_through_next_row import capture_intra
from stage_au4_vcl4_l0_grid import ADMISSION, ENTROPY


START, LAST = 20160, 24239
RESULT = "sony-b-au4-vcl6-complete-rtl.json"


def driver(source):
    source = five_driver(source)
    source = change(source, "constexpr unsigned fifth_vcl_start = 16080, fifth_vcl_end = 20159;",
                    f"constexpr unsigned fifth_vcl_start = 16080, sixth_vcl_start = {START}, sixth_vcl_end = {LAST};")
    source = change(source, "address == fifth_vcl_start; }", "address == fifth_vcl_start || address == sixth_vcl_start; }")
    source = change(source, "sample.x <= fifth_vcl_end", "sample.x <= sixth_vcl_end")
    source = change(source, "sample.x + 1 == fifth_vcl_start || sample.x == native_last);",
                    "sample.x + 1 == fifth_vcl_start || sample.x + 1 == sixth_vcl_start || sample.x == native_last);")
    source = change(source, 'count == fifth_vcl_end + 1, "expected five complete original AU4 VCLs"',
                    'count == sixth_vcl_end + 1, "expected six complete original AU4 VCLs"')
    source = change(source, """        if (address == intra_case.address) {""",
                    """        if (address == sixth_vcl_start) std::cout << "PACKED_FIFTH_CYCLES " << dut.cycles() << '\\n';
        if (address == intra_case.address) {""")
    return change(source, "address + 1 != fifth_vcl_start && address + 1 < count)",
                  "address + 1 != fifth_vcl_start && address + 1 != sixth_vcl_start && address + 1 < count)")


def raster(source):
    return change(five_raster(source), "rows_y = 1344, rows_c = 672", "rows_y = 1616, rows_c = 808")


def inter_source(args, native, start, last, *, capture_first=0):
    prefix = args.reference / "private-original-au0-through-au5.h264"
    manifest_path = args.fixture / "packet_manifest.json"
    ffmpeg = shutil.which(args.ffmpeg)
    require(ffmpeg is not None and digest(Path(ffmpeg)) == json.loads(EXTENSION.read_text())["stock_ffmpeg_sha256"] and
            digest(prefix) == native["original_six_access_units_sha256"] and digest(manifest_path) == native["packet_manifest_sha256"],
            "expected unchanged original six-AU prefix, stock FFmpeg and packet manifest")
    with TemporaryDirectory(dir=args.output, prefix="producer-") as source_workspace:
        trace, taps = tap_source(args, prefix, last, Path(source_workspace), start=start, intra_mb=None)
        records = probe.details(trace)[4]
    require(list(records) == list(range(start, last + 1)), "inter source macroblock span differs")
    frame = probe.stock(ffmpeg, prefix, json.loads(manifest_path.read_text()), native)[4]
    stock = args.output / "private-original-stock-macroblocks.i420"
    with stock.open("xb") as output:
        for address, planes in enumerate(audit.au2.macroblocks(frame, capture_first, last), capture_first):
            if address in records:
                entry = records[address]
                require(tuple(bytes.fromhex(value) for _, value in sorted(entry["RECON"])) == planes and not entry["NEXT_MB"][0][2],
                        f"unexpected intra or non-stock reconstruction at original MB{address}")
            output.write(b"".join(planes))
    return {str(address): case for address, case in records.items()}, taps, stock


def verify_source(records, header):
    syntax = sha256()
    inter4 = []
    for address, record in records.items():
        mb, = record["NEXT_MB"]
        grid = record["NEXT_GRID"]
        phases = {phase: values for phase, *values in record["CABAC"]}
        address = int(address)
        require(len(grid) == 16 and all(cell[0] == 0 and cell[2:4] == [0, 65536] for cell in grid) and
                not mb[6] and phases["terminate"][3] == (address == LAST), f"unexpected VCL6 mode or terminate at MB{address}")
        syntax.update(json.dumps([address, mb, grid, record.get("SLICE_SUB", []), phases], separators=(",", ":")).encode() + b"\n")
        if mb[7] & 15 and not mb[8]:
            inter4.append(address)
    require(syntax.hexdigest() == header["cabac_and_reference_trace_sha256"] and
            len(inter4) == header["mode_counts"]["coded_inter4_luma"] and [LAST, *phases["terminate"]] == header["native_positive_terminate"],
            "complete original VCL6 source seal differs")
    print(f"source: {len(records):,} original all-L0 VCL6 macroblocks, {len(inter4)} inter4, exact native trace", flush=True)
    return inter4


def replay(args, model, schedule, intra, previous, stock, expected, inter4, header):
    name, syntax, prediction, reference, ordered = schedule
    out = args.output / name
    out.mkdir(mode=0o700)
    log, capture = out / "model.log", out / "decoded-through-vcl6-macroblocks.i420"
    resources = out / "resources.txt"
    with log.open("xb") as stream:
        result = subprocess.run(["/usr/bin/time", "-f", "seconds=%e maxrss_kib=%M", "-o", resources, model,
                                 args.au0, args.au3, str(syntax), args.output / "private-vectors.txt", args.output / "private-colocated.txt",
                                 str(LAST + 1), capture, str(prediction), str(reference), str(int(ordered)), intra],
                                cwd=out, stdout=stream, stderr=subprocess.STDOUT, timeout=1500)
    lines = log.read_bytes().splitlines()
    require(result.returncode == 0, lines[-1].decode() if lines else f"joined model failed with status {result.returncode}")
    older = args.vcl5 / name
    sealed_log = older / log.name
    sealed_capture = older / "decoded-through-vcl5-macroblocks.i420"
    prior_motion = (older / "au4-raster-direct.log").read_bytes()
    actual_motion = (out / "au4-raster-direct.log").read_bytes()
    require(digest(sealed_log) == previous["verilator_log_sha256"] and digest(sealed_capture) == previous["joined_i420_sha256"] and
            lines[:len(prefix := sealed_log.read_bytes().splitlines()[:-2])] == prefix and actual_motion.startswith(prior_motion),
            "VCL6 changed an earlier original slice transcript")
    with capture.open("rb") as stream:
        require(sha256(stream.read(sealed_capture.stat().st_size)).hexdigest() == previous["joined_i420_sha256"],
                "VCL6 changed the earlier reconstructed prefix")
    require(digest(capture) == digest(stock) and capture.stat().st_size == (LAST + 1) * 384,
            "joined macroblock-ordered I420 differs from independent stock")
    sixth_motion = out / "vcl6-direct.log"
    sixth_motion.write_bytes(actual_motion[len(prior_motion):])
    direct = first.check_neighbors(sixth_motion, expected[240:])
    boundary, = [int(line.split()[1]) for line in lines if line.startswith(b"PACKED_FIFTH_CYCLES ")]
    peak, = [int(line.split()[1]) for line in lines if line.startswith(b"PACKED_PEAK_CREDITS ")]
    _, count, total = lines[-1].decode().split()
    sixth = [fields for line in lines[len(prefix):] if (fields := line.split())]
    reads = [int(fields[6]) for fields in sixth if fields[0] in MB_TAGS]
    coded4 = [list(map(int, fields[1:])) for fields in sixth if fields[0] == b"INTER4"]
    stops = [list(map(int, line.split()[1:])) for line in lines if line.startswith(b"VCL_END ")]
    require(int(count) == LAST + 1 and len(reads) == LAST - START + 1 and len(stops) == 6 and
            stops[-1] == [*header["native_positive_terminate"], header["cabac_payload_bytes"]] and
            boundary == previous["total_cycles"] and peak == (4 if ordered else 1), "complete original VCL6 terminal or coverage differs")
    require([item[0] for item in coded4] == inter4 and all(item[1] == 26 for item in coded4), "original VCL6 inter4 retirement differs")
    print(f"{name}: VCL6 {int(total) - boundary:,} cycles, six slices {int(total):,}", flush=True)
    return {"cycles_through_vcl5": boundary, "vcl6_cycles": int(total) - boundary, "total_cycles": int(total),
            "vcl6_raster_direct_candidates": direct, "vcl6_aligned_32_byte_reference_beats": sum(reads),
            "peak_reference_credits": peak, "vcl6_positive_termination": stops[-1],
            "vcl6_inter4_retired_macroblocks": len(coded4), "joined_i420_sha256": digest(capture),
            "vcl6_direct_log_sha256": digest(sixth_motion), "verilator_log_sha256": digest(log),
            "resources": resources.read_text().strip()}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "oracle", "donor", "au0", "au3", "output", "reference", "fixture", "headers", "sparse_workers", "vcl5"):
        parser.add_argument(name, type=lambda argument: Path(argument).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    control, _, donor = verified_inputs(args)
    prior_path = HERE / OLD_RESULT
    prior, native = (json.loads(path.read_text()) for path in (prior_path, probe.SOURCE))
    header = native["pictures"][0]["slices"][5]
    workers = tuple(args.sparse_workers / name for name in (RECON, SPARSE_CHROMA))
    require(all(digest(path) == prior["compiled_sources_sha256"][path.name] for path in workers), "sealed sparse workers changed")
    args.output.mkdir(mode=0o700)
    records, taps, stock = inter_source(args, native, START, LAST)
    inter4 = verify_source(records, header)
    with stock.open("rb") as stream:
        require(sha256(stream.read(prior["stock_macroblock_order_i420_bytes"])).hexdigest() == prior["stock_macroblock_order_i420_sha256"],
                "independent stock changed before VCL6")
    intra = args.vcl5 / "private-intra-16327.txt"
    require(digest(intra) == prior["intra_vector_sha256"], "sealed original intra stimulus changed")
    for name, key in (("private-vectors.txt", "joined_inter_input_sha256"), ("private-colocated.txt", "joined_colocated_input_sha256")):
        path = args.vcl5 / name
        require(digest(path) == prior[key], f"sealed complete five-slice input changed at {name}")
        shutil.copyfile(path, args.output / name)
    expected = append_vectors(args, header, records, args.output / "private-vectors.txt", args.output / "private-colocated.txt",
                              START, LAST, complete_slice=True)
    model, compiled = build(args, control, donor, driver=driver, top=sparse_top, raster=raster,
                            extra_sources=(*workers, HERE / ADMISSION),
                            source_overrides=((ENTROPY, witness_entropy), ("b_intra_predict.inc", capture_intra)))
    require(all(value == prior["compiled_sources_sha256"][key] for key, value in compiled.items()
                if key not in {"au4_vcl_raster.inc", "sony_b_intra_tb.cpp"}), "complete VCL6 changed any RTL")
    report = {"schema": "hawkeye-sony-au4-vcl6-complete-rtl-v1", "physical": False, "source_au": 4,
              "prior_vcl5_complete_rtl_sha256": digest(prior_path), "vcl6_native_span": [START, LAST],
              "vcl6_cabac_payload_sha256": header["cabac_payload_sha256"],
              "vcl6_cabac_and_reference_trace_sha256": header["cabac_and_reference_trace_sha256"],
              "vcl6_ffmpeg_source_taps_sha256": taps, "stock_macroblock_order_i420_sha256": digest(stock),
              "stock_macroblock_order_i420_bytes": stock.stat().st_size, "stock_i420_region_dimensions": [3840, 1616],
              "compiled_sources_sha256": compiled, "intra_vector_sha256": digest(intra),
              "joined_inter_input_sha256": digest(args.output / "private-vectors.txt"),
              "joined_colocated_input_sha256": digest(args.output / "private-colocated.txt"),
              "build_resources": (args.output / "rtl-build-resources.txt").read_text().strip(), "results": {}}
    for schedule in (WIDE_SCHEDULES[0], WIDE_SCHEDULES[-1]):
        name = schedule[0]
        report["results"][name] = replay(args, model, schedule, intra, prior["results"][name], stock, expected, inter4, header)
        (args.output / RESULT).write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
