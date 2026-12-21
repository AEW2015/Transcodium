#!/usr/bin/env python3
"""Finish original Sony AU4 VCL5 through positive termination in the same sparse decoder."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from probe_au4_vcl3 import EXTENSION, probe
from replay_au4_packed_reference import HERE, MB_TAGS, build, change, digest, require, verified_inputs
from replay_au4_packed_schedules import RECON, SPARSE_CHROMA, WIDE_SCHEDULES, sparse_top
from replay_au4_vcl3_sparse import append_vectors, first, l0_grid_motion
from replay_au4_vcl5_first_intra import MB, START, checked_source, witness_entropy
from replay_au4_vcl5_through_next_row import INPUTS, LAST as OLD_LAST, RESULT as OLD_RESULT, capture_intra
from replay_au4_vcl5_through_next_row import driver as prefix_driver, raster as prefix_raster
from stage_au4_vcl4_l0_grid import ADMISSION, ENTROPY


LAST = 20159
GRIDS = [16203, 16722, 17170, 17529, 18371]
RESULT = "sony-b-au4-vcl5-complete-rtl.json"


def driver(source):
    source = prefix_driver(source)
    source = change(source, f"fifth_prefix_end = {OLD_LAST}", f"fifth_vcl_end = {LAST}")
    source = change(source, "sample.x <= fifth_prefix_end", "sample.x <= fifth_vcl_end")
    source = change(source, "sample.x + 1 == fifth_vcl_start);", "sample.x + 1 == fifth_vcl_start || sample.x == native_last);")
    source = change(source, 'count == fifth_prefix_end + 1, "expected four complete slices and the original intra next-row check"',
                    'count == fifth_vcl_end + 1, "expected five complete original AU4 VCLs"')
    return change(source, "address + 1 != fifth_vcl_start)", "address + 1 != fifth_vcl_start && address + 1 < count)")


def raster(source):
    return change(prefix_raster(source), "rows_y = 1120, rows_c = 560", "rows_y = 1344, rows_c = 672")


def verify_source(records, header, prior):
    leading = {key: record for key, record in records.items() if int(key) <= OLD_LAST}
    require(sha256(json.dumps(leading, separators=(",", ":")).encode()).hexdigest() == prior["vcl5_source_trace_details_sha256"],
            "complete source trace changed the sealed original VCL5 prefix")
    syntax = sha256()
    grids, inter4, intra = [], [], []
    for address, record in records.items():
        mb, = record["NEXT_MB"]
        grid, subparts = (record.get(name, []) for name in ("NEXT_GRID", "SLICE_SUB"))
        phases = {name: values for name, *values in record["CABAC"]}
        address = int(address)
        require(phases["terminate"][3] == (address == LAST), f"unexpected source termination at MB{address}")
        require(len(grid) == (0 if mb[2] else 16) and all(cell[0] == 0 and cell[2:4] == [0, 65536] for cell in grid),
                f"unexpected source reference topology at MB{address}")
        syntax.update(json.dumps([address, mb, grid, subparts, phases], separators=(",", ":")).encode() + b"\n")
        if mb[6]:
            grids.append([address, 12, len(record["MVD_CONTEXT"]), 0x2115, *(value for part in l0_grid_motion(record) for value in part[2:])])
        if mb[2]:
            intra.append(address)
        elif mb[7] & 15 and not mb[8]:
            inter4.append(address)
    require(syntax.hexdigest() == header["cabac_and_reference_trace_sha256"] and
            [item[0] for item in grids] == GRIDS and intra == [MB] and
            len(inter4) == header["mode_counts"]["coded_inter4_luma"] and
            [LAST, *phases["terminate"]] == header["native_positive_terminate"], "sealed original complete VCL5 syntax inventory differs")
    print(f"source: {len(records):,} original macroblocks, {len(grids)} L0 grids and one intra; trace matches sealed audit", flush=True)
    return grids, inter4


def replay(args, model, schedule, intra, previous, stock, expected, grids, inter4, header):
    name, syntax, prediction, reference, ordered = schedule
    out = args.output / name
    out.mkdir(mode=0o700)
    log, capture = out / "model.log", out / "decoded-through-vcl5-macroblocks.i420"
    resources = out / "resources.txt"
    with log.open("xb") as stream:
        result = subprocess.run(["/usr/bin/time", "-f", "seconds=%e maxrss_kib=%M", "-o", resources, model,
                                 args.au0, args.au3, str(syntax), args.output / "private-vectors.txt", args.output / "private-colocated.txt",
                                 str(LAST + 1), capture, str(prediction), str(reference), str(int(ordered)), intra],
                                cwd=out, stdout=stream, stderr=subprocess.STDOUT, timeout=1500)
    lines = log.read_bytes().splitlines()
    require(result.returncode == 0, lines[-1].decode() if lines else f"joined model failed with status {result.returncode}")
    older = args.vcl5_prefix / name
    sealed_log = older / log.name
    sealed_capture = older / "decoded-through-mb16567-macroblocks.i420"
    prior_motion = (older / "au4-raster-direct.log").read_bytes()
    actual_motion = (out / "au4-raster-direct.log").read_bytes()
    require(digest(sealed_log) == previous["verilator_log_sha256"] and digest(sealed_capture) == previous["joined_i420_sha256"] and
            lines[:len(prefix := sealed_log.read_bytes().splitlines()[:-2])] == prefix and actual_motion.startswith(prior_motion),
            "complete VCL5 changed an earlier slice, the next-row checkpoint or the original joined transcript")
    with capture.open("rb") as stream:
        require(sha256(stream.read(sealed_capture.stat().st_size)).hexdigest() == previous["joined_i420_sha256"],
                "complete VCL5 changed the sealed reconstructed prefix")
    require(digest(capture) == digest(stock) and capture.stat().st_size == (LAST + 1) * 384,
            "joined macroblock-ordered I420 capture differs from independent stock")
    vcl4_direct = (args.vcl4 / name / "au4-raster-direct.log").read_bytes()
    require(actual_motion.startswith(vcl4_direct), "complete VCL5 changed earlier spatial Direct records")
    fifth_motion = out / "vcl5-direct.log"
    fifth_motion.write_bytes(actual_motion[len(vcl4_direct):])
    motion_count = first.check_neighbors(fifth_motion, expected[240:])
    limit, = [int(line.split()[1]) for line in lines if line.startswith(b"PACKED_FOURTH_CYCLES ")]
    peak, = [int(line.split()[1]) for line in lines if line.startswith(b"PACKED_PEAK_CREDITS ")]
    _, count, total = lines[-1].decode().split()
    reads = [int(fields[6]) for line in lines if (fields := line.split())[0] in MB_TAGS]
    coded_grid = [list(map(int, fields[1:])) for line in lines if (fields := line.split())[0] == b"L0_GRID" and int(fields[1]) >= START]
    coded4 = [list(map(int, fields[1:])) for line in lines if (fields := line.split())[0] == b"INTER4" and int(fields[1]) >= START]
    stops = [list(map(int, line.split()[1:])) for line in lines if line.startswith(b"VCL_END ")]
    require(int(count) == LAST + 1 and len(reads) == LAST and len(stops) == 5 and
            stops[-1] == [*header["native_positive_terminate"], header["cabac_payload_bytes"]] and
            limit == previous["checkpoints"]["PACKED_FOURTH_CYCLES"][0] and peak == (4 if ordered else 1),
            "complete original VCL5 retirement, earlier cycles or reference traffic changed")
    require(coded_grid == grids and [item[0] for item in coded4] == inter4 and all(item[1] == 26 for item in coded4),
            "complete original VCL5 L0 grid or inter4 retirement changed")
    print(f"{name}: VCL5 {int(total) - limit:,} cycles, five slices {int(total):,}", flush=True)
    return {"cycles_through_vcl4": limit, "vcl5_cycles": int(total) - limit, "total_cycles": int(total),
            "cycles_after_mb16567": int(total) - previous["joined_cycles"], "vcl5_raster_direct_candidates": motion_count,
            "vcl5_aligned_32_byte_reference_beats": sum(reads[START:]), "peak_reference_credits": peak,
            "vcl5_positive_termination": stops[-1], "vcl5_l0_grid_commits_and_motion": coded_grid,
            "vcl5_inter4_retired_macroblocks": len(coded4), "joined_i420_sha256": digest(capture),
            "vcl5_direct_log_sha256": digest(fifth_motion), "verilator_log_sha256": digest(log),
            "resources": resources.read_text().strip()}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "oracle", "donor", "au0", "au3", "output", "reference", "fixture", "headers", "sparse_workers",
                 "vcl4", "vcl5_prefix"):
        parser.add_argument(name, type=lambda argument: Path(argument).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    control, _, donor = verified_inputs(args)
    prior_path = HERE / OLD_RESULT
    prior, native = (json.loads(path.read_text()) for path in (prior_path, probe.SOURCE))
    header = native["pictures"][0]["slices"][4]
    checkpoint = json.loads(EXTENSION.read_text())["pictures"][0]["checkpoints"]["first_intra_8x8"]
    workers = tuple(args.sparse_workers / name for name in (RECON, SPARSE_CHROMA))
    require(all(digest(path) == prior["compiled_sources_sha256"][path.name] for path in workers), "sealed sparse workers changed")
    args.output.mkdir(mode=0o700)
    stock = args.output / "private-original-stock-macroblocks.i420"
    with TemporaryDirectory(dir=args.output, prefix="producer-") as source_workspace:
        records, (intra, _), taps = checked_source(args, native, checkpoint, last=LAST, stock_capture=stock,
                                                    source_workspace=Path(source_workspace))
    grids, inter4 = verify_source(records, header, prior)
    require(digest(intra) == prior["intra_vector_sha256"], "sealed original intra fixture changed")
    with stock.open("rb") as stream:
        require(sha256(stream.read(prior["stock_macroblock_order_i420_bytes"])).hexdigest() == prior["stock_macroblock_order_i420_sha256"],
                "independent stock changed before the former VCL5 boundary")
    for name, expected in INPUTS.items():
        path = args.vcl4 / name
        require(digest(path) == expected, f"sealed complete four-slice input changed at {name}")
        shutil.copyfile(path, args.output / name)
    expected = append_vectors(args, header, records, args.output / "private-vectors.txt", args.output / "private-colocated.txt",
                              START, LAST, complete_slice=True, l0_grid=True, omit_intra=True)
    model, compiled = build(args, control, donor, driver=driver, top=sparse_top, raster=raster,
                            extra_sources=(*workers, HERE / ADMISSION),
                            source_overrides=((ENTROPY, witness_entropy), ("b_intra_predict.inc", capture_intra)))
    require(all(value == prior["compiled_sources_sha256"][key] for key, value in compiled.items()
                if key not in {"au4_vcl_raster.inc", "sony_b_intra_tb.cpp"}),
            "complete VCL5 changed any RTL or the intra capture path")
    report = {"schema": "hawkeye-sony-au4-vcl5-complete-rtl-v1", "physical": False, "source_au": 4,
              "prior_vcl5_next_row_rtl_sha256": digest(prior_path), "vcl5_native_span": [START, LAST],
              "vcl5_cabac_payload_sha256": header["cabac_payload_sha256"],
              "vcl5_cabac_and_reference_trace_sha256": header["cabac_and_reference_trace_sha256"],
              "stock_macroblock_order_i420_bytes": stock.stat().st_size, "stock_macroblock_order_i420_sha256": digest(stock),
              "stock_i420_region_dimensions": [3840, 1344],
              "vcl5_source_trace_details_sha256": sha256(json.dumps(records, separators=(",", ":")).encode()).hexdigest(),
              "vcl5_ffmpeg_source_taps_sha256": taps, "compiled_sources_sha256": compiled,
              "intra_vector_sha256": digest(intra), "joined_inter_input_sha256": digest(args.output / "private-vectors.txt"),
              "joined_colocated_input_sha256": digest(args.output / "private-colocated.txt"),
              "build_resources": (args.output / "rtl-build-resources.txt").read_text().strip(), "results": {}}
    for schedule in (WIDE_SCHEDULES[0], WIDE_SCHEDULES[-1]):
        name = schedule[0]
        report["results"][name] = replay(args, model, schedule, intra, prior["results"][name], stock, expected, grids, inter4, header)
        (args.output / RESULT).write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
