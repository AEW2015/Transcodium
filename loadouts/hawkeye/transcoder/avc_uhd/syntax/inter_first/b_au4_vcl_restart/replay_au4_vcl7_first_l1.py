#!/usr/bin/env python3
"""Witness original AU4 VCL7 through its first coded AU3/L1 macroblock."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from probe_au4_vcl3 import EXTENSION, probe
from replay_au4_packed_reference import HERE, MB_TAGS, build, change, digest, require, verified_inputs
from replay_au4_packed_schedules import RECON, SPARSE_CHROMA, WIDE_SCHEDULES, sparse_top
from replay_au4_vcl3_sparse import append_vectors, first
from replay_au4_vcl4_complete import driver as four_driver, raster as four_raster
from replay_au4_vcl5_first_intra import witness_entropy
from replay_au4_vcl6_complete import inter_source
from stage_au4_vcl4_l0_grid import ADMISSION, ENTROPY


START, LAST = 24240, 27572
RESULT = "sony-b-au4-vcl7-first-l1-rtl.json"
MOTION = "avc_cabac_b_l1_intra_motion.sv"


def reference_aware_motion(source):
    source = change(source, "    logic c_present, c_available;",
                    """    logic c_matches;
    logic signed [15:0] a_mv_x, a_mv_y, b_mv_x, b_mv_y;
    logic [7:0] a_abs_x, a_abs_y, b_abs_x, b_abs_y;""")
    source = change(source, """    assign {c_present, c_available, unused_diagonal_mvd, c_mv_x, c_mv_y} =
        {c.present, c.available, c.abs_x, c.abs_y, c.mv_x, c.mv_y};""",
                    """    // The retained motion record describes one list. The other
    // list has no reference, no motion and no coded magnitude.
    assign unused_diagonal_mvd = {c.abs_x, c.abs_y};
    assign c_matches = c.present && c.available && c.list_l1 == saved_list_l1;
    assign {c_mv_x, c_mv_y} = c_matches ? {c.mv_x, c.mv_y} : '0;
    assign {a_abs_x, a_abs_y, a_mv_x, a_mv_y} = a_matches ? {a.abs_x, a.abs_y, a.mv_x, a.mv_y} : '0;
    assign {b_abs_x, b_abs_y, b_mv_x, b_mv_y} = b_matches ? {b.abs_x, b.abs_y, b.mv_x, b.mv_y} : '0;""")
    source = change(source, "assign a_matches = a.present && a.available;", "assign a_matches = a.present && a.available && a.list_l1 == saved_list_l1;")
    source = change(source, "assign b_matches = b.present && b.available;", "assign b_matches = b.present && b.available && b.list_l1 == saved_list_l1;")
    source = source.replace("c_available", "c_matches")
    source = change(source, "median(a.mv_x, b.mv_x, c_mv_x), median(a.mv_y, b.mv_y, c_mv_y)",
                    "median(a_mv_x, b_mv_x, c_mv_x), median(a_mv_y, b_mv_y, c_mv_y)")
    source = change(source, "else if (c_present)", "else if (c_matches)")
    return change(source, ".neighbor_x_sum(a.abs_x + b.abs_x), .neighbor_y_sum(a.abs_y + b.abs_y)",
                  ".neighbor_x_sum(a_abs_x + b_abs_x), .neighbor_y_sum(a_abs_y + b_abs_y)")


def driver(source):
    source = four_driver(source)
    source = change(source, "constexpr unsigned fourth_vcl_end = 16079;",
                    f"constexpr unsigned seventh_vcl_start = {START}, first_l1_end = {LAST};")
    source = change(source, "return address == 0 || address == second_vcl_start || address == third_vcl_start || address == fourth_vcl_start;",
                    "return address == seventh_vcl_start;")
    source = change(source, "sample.x <= fourth_vcl_end && (sample.direction == 1 || sample.direction == 4 || (sample.direction == 5 && sample.split_8x8))",
                    "sample.x <= first_l1_end && (sample.direction == 1 || sample.direction == 2 || sample.direction == 4)")
    if source.count("const unsigned handle = handles[0];") != 2:
        raise ValueError("sealed original start and prediction reference sites changed")
    source = source.replace("const unsigned handle = handles[0];", "const unsigned handle = handles[sample.direction == 2 ? 1 : 0];")
    source = change(source, "references[0][address + 4 * word + byte]",
                    "references[handle == handles[1] ? 1 : 0][address + 4 * word + byte]")
    source = change(source, "    Predictor dut(count - 1, true);", "    Predictor dut(count - 1, false);")
    source = change(source, 'count == fourth_vcl_end + 1, "expected four complete original AU4 VCLs"',
                    'count == first_l1_end + 1, "expected the VCL7 prefix through the first coded L1 macroblock"')
    source = change(source, "    for (unsigned address = 0; address < count; ++address) {",
                    "    for (unsigned address = seventh_vcl_start; address < count; ++address) {")
    source = change(source, "            if (address + 1 != second_vcl_start && address + 1 != third_vcl_start && address + 1 != fourth_vcl_start && address + 1 < count)",
                    """            if (sample.direction == 2)
                std::cout << "L1_READ " << address << ' ' << dut.reference_handle() << ' ' << result[0] << ' '
                          << sample.mv_x << ' ' << sample.mv_y << '\\n';
            if (address <= first_l1_end)""")
    return source


def raster(source):
    source = change(four_raster(source), "rows_y = 1072, rows_c = 536", "rows_y = 1840, rows_c = 920")
    source = change(source, "count == macroblocks * 384", f"count == (macroblocks - {START}) * 384")
    return change(source, "for (unsigned address = 0; address < macroblocks; ++address)",
                  f"for (unsigned address = {START}; address < macroblocks; ++address)")


def verify_source(records, checkpoint):
    for address, record in records.items():
        grid = record["NEXT_GRID"]
        l1 = int(address) == LAST
        require(len(grid) == 16 and not record["NEXT_MB"][0][6] and
                all(cell[0] == int(l1) and cell[2:4] == [0, 65539 if l1 else 65536] for cell in grid),
                f"unexpected list or partition at original MB{address}")
    last = records[str(LAST)]
    motion, = checkpoint["motion"]
    require({phase: data for phase, *data in last["CABAC"]} == checkpoint["cabac"] and
            [sha256(bytes.fromhex(value)).hexdigest() for _, value in sorted(last["RECON"])] ==
            [checkpoint["stock_reconstructed_plane_sha256"][plane] for plane in ("Y", "Cb", "Cr")] and
            all(row[4:] == motion["quarter_pel_xy"] for row in last["NEXT_GRID"]),
            "sealed first coded L1 source landmark changed")
    print("source: original VCL7 prefix through MB27572 matches stock, first L1 uses AU3", flush=True)


def replay(args, model, schedule, records, expected, stock, header):
    name, syntax, prediction, reference, ordered = schedule
    out = args.output / name
    out.mkdir(mode=0o700)
    log, capture = out / "model.log", out / "decoded-vcl7-first-l1-macroblocks.i420"
    with log.open("xb") as stream:
        result = subprocess.run([model, args.au0, args.au3, str(syntax), args.output / "private-vectors.txt",
                                 args.output / "private-colocated.txt", str(LAST + 1), capture, str(prediction),
                                 str(reference), str(int(ordered))], cwd=out, stdout=stream, stderr=subprocess.STDOUT, timeout=600)
    lines = log.read_bytes().splitlines()
    require(result.returncode == 0, lines[-1].decode() if lines else f"L1 witness failed with status {result.returncode}")
    events = {}
    for tag in ("VCL_START", "L1_READ", "FIRST_ROW_END 27573", "PACKED_PEAK_CREDITS", "VCL_TOTAL"):
        expected_tag = tag.partition(" ")[0]
        event, = [list(map(int, line.split()[1:])) for line in lines if line.startswith(tag.encode() + b" ")]
        events[expected_tag] = event
    l1 = events["L1_READ"]
    phase = {name: values for name, *values in records[str(LAST)]["CABAC"]}["terminate"]
    macroblocks = [fields for line in lines if (fields := line.split())[0] in MB_TAGS]
    require(events["VCL_START"] == [START, 0, 0, 9, 510, header["initial_cabac_offset"]] and
            l1[:2] == [LAST, 0x3124] and l1[2] > 0 and l1[3:] == [16, -1] and
            int(macroblocks[-1][2]) == 0x3124 and int(macroblocks[-1][6]) == l1[2] and
            all(int(row[2]) == 0x2115 for row in macroblocks[:-1]) and
            events["FIRST_ROW_END"][:5] == [LAST + 1, *phase] and len(macroblocks) == LAST - START + 1,
            "first L1 decode did not route exactly to AU3 or continue the original CABAC stream")
    require(digest(capture) == digest(stock) and capture.stat().st_size == (LAST - START + 1) * 384,
            "VCL7 L1 witness differs from independent stock reconstruction")
    direct = first.check_neighbors(out / "au4-raster-direct.log", expected[240:])
    print(f"{name}: original first L1 MB{LAST} matched {l1[2]} AU3 reads and stock reconstruction", flush=True)
    return {"checkpoints": events, "l0_aligned_beats": sum(int(row[6]) for row in macroblocks[:-1]),
            "l1_aligned_beats": l1[2], "direct_raster_candidates": direct, "stock_matched_i420_sha256": digest(capture),
            "verilator_log_sha256": digest(log)}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "oracle", "donor", "au0", "au3", "output", "reference", "fixture", "headers", "sparse_workers"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    control, _, donor = verified_inputs(args)
    native = json.loads(probe.SOURCE.read_text())
    header = native["pictures"][0]["slices"][6]
    checkpoint = json.loads(EXTENSION.read_text())["pictures"][0]["checkpoints"]["first_l1"]
    previous_path = HERE / "sony-b-au4-vcl5-complete-rtl.json"
    previous = json.loads(previous_path.read_text())
    workers = tuple(args.sparse_workers / name for name in (RECON, SPARSE_CHROMA))
    require(all(digest(path) == previous["compiled_sources_sha256"][path.name] for path in workers), "sealed sparse workers changed")
    args.output.mkdir(mode=0o700)
    records, hashes, stock = inter_source(args, native, START, LAST, capture_first=START)
    verify_source(records, checkpoint)
    expected = append_vectors(args, header, records, args.output / "private-vectors.txt", args.output / "private-colocated.txt",
                              START, LAST, complete_slice=False, allow_l1_16x16=True)
    model, compiled = build(args, control, donor, driver=driver, top=sparse_top, raster=raster,
                            extra_sources=(*workers, HERE / ADMISSION),
                            source_overrides=((ENTROPY, witness_entropy), (MOTION, reference_aware_motion)))
    require(all(value == previous["compiled_sources_sha256"][key] for key, value in compiled.items()
                if key not in {"au4_vcl_raster.inc", "sony_b_intra_tb.cpp", "b_intra_predict.inc", MOTION}),
            "coded L1 witness changed another RTL source")
    result = {"schema": "hawkeye-sony-au4-vcl7-first-l1-rtl-v1", "physical": False, "source_au": 4, "native_span": [START, LAST],
              "vcl7_cabac_payload_sha256": header["cabac_payload_sha256"], "source_checkpoint_sha256": digest(EXTENSION),
              "source_taps_sha256": hashes, "reference_rasters_sha256": control["reference_rasters_sha256"],
              "vcl7_prefix_source_trace_sha256": sha256(json.dumps(records, separators=(",", ":")).encode()).hexdigest(),
              "stock_macroblock_order_i420_sha256": digest(stock), "stock_macroblock_order_i420_bytes": stock.stat().st_size,
              "compiled_sources_sha256": compiled, "build_resources": (args.output / "rtl-build-resources.txt").read_text().strip(),
              "results": {}}
    for schedule in (WIDE_SCHEDULES[0], WIDE_SCHEDULES[-1]):
        name = schedule[0]
        result["results"][name] = replay(args, model, schedule, records, expected, stock, header)
        (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
