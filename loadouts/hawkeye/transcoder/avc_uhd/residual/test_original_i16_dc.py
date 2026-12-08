#!/usr/bin/env python3
"""Check residual map and levels from private original Sony post-QP seams."""

import argparse
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess

from test_i16_dc_map import digest


HERE = Path(__file__).resolve().parent
CABAC = HERE.parent / "cabac"
ENGINE = CABAC / "avc_cabac_bin_decoder.sv"
ENGINE_SHA256 = "eccf626ff5ff5c51231c569d2c26f01064b3cbda471ff440a49544f1200d1341"
SONY_SHA256 = "9343f4e3b636fe0f972086d8b4d804793d05a231d959b0ad085b1fa8b8c1a298"
WITH_PPS_SHA256 = "f9ac703065640703e36ad5eecda0f192c3d3a64544daed15a0b9353923d39a21"
TOP = "original_i16_dc_tb"
SCAN_TO_RASTER = [0, 1, 4, 8, 5, 2, 3, 6, 9, 12, 13, 10, 7, 11, 14, 15]
EXPECTED = HERE / "original-i16-dc.json"
FIELDS = ("cod_range", "cod_offset", "slice_qpy", "tail_first_bit", "i16_dc_cbf",
          "i16_dc_significance_mask", "i16_dc_last", "map_bits", "map_cod_range", "map_cod_offset",
          "levels_bits", "levels_cod_range", "levels_cod_offset")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def replace(source, old, new):
    require(source.count(old) == 1, f"expected one CABAC source anchor: {old}")
    return source.replace(old, new)


def stage_arithmetic(output):
    require(digest(ENGINE) == ENGINE_SHA256, "CABAC source differs from the checked test seam")
    source = replace(ENGINE.read_text(), "    input  logic       start_valid,", """    input  logic       test_seed_valid,
    input  logic [8:0] test_seed_range, test_seed_offset,
    input  logic       start_valid,""")
    source = replace(source, "                AWAIT_START: if (start_valid && start_ready) begin",
                     """                AWAIT_START: if (test_seed_valid && start_ready) begin
                    cod_range <= test_seed_range;
                    cod_offset <= test_seed_offset;
                    phase <= AWAIT_COMMAND;
                end else if (start_valid && start_ready) begin""")
    output.write_text(source)


def load_rows(seams, oracle):
    source = json.loads(seams.read_text())
    require(len(source) == 232, "expected all 232 original I-slice seams")
    source = {(row["au"], row["first_mb"]): row for row in source if row["mb_type"] in (19, 23)}
    rows = json.loads(oracle.read_text())
    require(len(source) == len(rows) == 143 and set(source) == {(row["au"], row["first_mb"]) for row in rows},
            "the oracle must cover each original I16 first macroblock")
    for index, row in enumerate(rows):
        match = source[row["au"], row["first_mb"]]
        require(all(row[key] == value for key, value in match.items()), f"oracle changed source seam {index}")
        tail = row["tail_hex"]
        levels = row["i16_dc_levels_scan"]
        require(row["left_available"] is row["top_available"] is False and
                0 <= row["tail_first_bit"] < 8 and re.fullmatch(r"(?:[0-9a-f]{2}){1,24}", tail) and
                len(levels) == 16 and sum((value != 0) << bit for bit, value in enumerate(levels)) == row["i16_dc_significance_mask"],
                f"invalid original slice-start fixture {index}")
    return rows


def build(work, verilator, ac=False):
    model = work / "obj"
    arithmetic = work / ENGINE.name
    stage_arithmetic(arithmetic)
    environment = runpy.run_path(str(HERE.parents[2] / "tests/hevc-native-replay/replay.py"))["verilator_environment"](verilator)
    sources = [arithmetic, CABAC / "avc_cabac_context_rom.sv", CABAC / "avc_cabac_context_init.sv",
               HERE / "avc_cabac_i16_dc_map.sv", HERE / "avc_cabac_i16_dc_level.sv", HERE / f"{TOP}.sv", HERE / f"{TOP}.cpp"]
    parameters = ["-GCATEGORY1_AC=1'b1"] if ac else []
    with (work / "build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "2", "--Mdir", model,
                        "--top-module", TOP, f"-I{CABAC}", *parameters, *sources], env=environment, stdout=output,
                       stderr=subprocess.STDOUT, check=True, timeout=180)
    return model / f"V{TOP}", {path.name: digest(path) for path in (
        *sources, CABAC / "avc_cabac_tables.svh", CABAC / "avc_cabac_context_420_table.svh")}


def run(work, verilator, seams, oracle):
    work.mkdir(mode=0o700, parents=True)
    vectors = work / "private-vectors.txt"
    rows = load_rows(seams, oracle)
    with vectors.open("x") as stream:
        for index, row in enumerate(rows):
            values = [index, *(row[key] for key in FIELDS), *row["i16_dc_levels_scan"], row["tail_hex"]]
            stream.write(" ".join(map(str, values)) + "\n")
    executable, compiled = build(work, verilator)
    observations = []
    compared_levels = sum(bool(value) for row in rows for value in row["i16_dc_levels_scan"])
    consumed = sum(row["levels_bits"] for row in rows)
    normalized = work / "normalized-levels.json"
    for stalls in (0, 3):
        transcript = subprocess.check_output([executable, vectors, str(stalls)], text=True, timeout=60)
        (work / f"stalls-{stalls}.log").write_text(transcript)
        *levels, terminal = transcript.splitlines()
        require(terminal == f"AVC_ORIGINAL_I16_DC_PASS blocks=143 coefficients={compared_levels} tail_bits={consumed} stalls={stalls}" and
                len(levels) == len(rows), "missing residual comparison result")
        reproduced = []
        for index, (line, row) in enumerate(zip(levels, rows, strict=True)):
            label, ordinal, *encoded_levels = line.split()
            values = list(map(int, encoded_levels))
            require(label == "L" and int(ordinal) == index and values == row["i16_dc_levels_scan"], "reported signed levels differ")
            reproduced.append({"au": row["au"], "first_mb": row["first_mb"], "mb_type": row["mb_type"],
                               "slice_qpy": row["slice_qpy"], "mb_qpy": row["mb_qpy"], "levels_scan": values})
        public_fields = {"scan_to_raster": SCAN_TO_RASTER, "blocks": reproduced}
        if stalls == 0:
            normalized.write_text(json.dumps(public_fields, indent=2) + "\n")
        else:
            require(json.loads(normalized.read_text()) == public_fields, "read or result stalls changed the output")
        observations.append({"first_i16_macroblocks": len(levels), "coefficients": compared_levels,
                             "source_bits_consumed": consumed, "source_and_result_stalls": stalls})
    return {"scope": "Sony first I16 luma DC map and levels through real RTL CABAC from checked post-QP seeds",
            "physical_hardware": False, "arithmetic_seeded_at_post_qp": True, "scan_to_raster": SCAN_TO_RASTER,
            "original_seams_sha256": digest(seams), "independent_oracle_sha256": digest(oracle),
            "normalized_levels_sha256": digest(normalized), "original_cabac_sha256": digest(ENGINE),
            "compiled_sources_sha256": compiled,
            "distinct_significance_maps": len({row["i16_dc_significance_mask"] for row in rows}),
            "observations": observations}


def attach_pps(work, clip, ffmpeg):
    require(digest(clip) == SONY_SHA256, "PPS trace requires the original Sony clip")
    log = work / "pps-headers.log"
    with log.open("wb") as output:
        subprocess.run([ffmpeg, "-nostdin", "-v", "info", "-nostats", "-copyts", "-i", clip, "-map", "0:v:0",
                        "-c:v", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"],
                       stdout=subprocess.DEVNULL, stderr=output, timeout=180, check=True)
    packets = re.split(r"(?m)^\[trace_headers @ [^\]]+\] Packet: \d+ bytes[^\n]*\n", log.read_text())[1:]
    require(len(packets) == 435, "unexpected Sony packet count in the PPS trace")
    source = json.loads((work / "normalized-levels.json").read_text())
    for row in source["blocks"]:
        slices = re.split(r"\[trace_headers @ [^\]]+\] Slice Header\n", packets[row["au"]])[1:]
        require(len(slices) == 8, f"unexpected slice count in Sony access unit {row['au']}")
        matches = []
        for header in slices:
            first_mb = re.search(r"\sfirst_mb_in_slice\s+[01]+ = (\d+)", header)
            pps = re.search(r"\spic_parameter_set_id\s+[01]+ = (\d+)", header)
            require(first_mb and pps, f"incomplete slice header in Sony access unit {row['au']}")
            if int(first_mb.group(1)) == row["first_mb"]:
                matches.append(int(pps.group(1)))
        require(len(matches) == 1, f"ambiguous PPS for source block {row['au']}, {row['first_mb']}")
        row["pps_id"] = matches[0]
    output = work / "normalized-levels-with-pps.json"
    with output.open("x") as stream:
        stream.write(json.dumps(source, indent=2) + "\n")
    require(digest(output) == WITH_PPS_SHA256, "the normalized levels and original PPS differ from the checked replay")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="new private directory for the actual input tails and results")
    parser.add_argument("seams", type=Path)
    parser.add_argument("oracle", type=Path)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--clip", type=Path, help="original Sony clip for optional PPS matching")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="stock ffmpeg with trace_headers for PPS matching")
    args = parser.parse_args()
    tool = Path(shutil.which(args.verilator) or args.verilator).absolute()
    result = run(args.work.resolve(), tool, args.seams, args.oracle)
    report = args.work / EXPECTED.name
    report.write_text(json.dumps(result, indent=2) + "\n")
    require(result == json.loads(EXPECTED.read_text()), "original residual replay differs from the checked receipt")
    if args.clip is not None:
        print(attach_pps(args.work, args.clip, args.ffmpeg))
    print(report)
