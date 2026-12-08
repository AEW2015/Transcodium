#!/usr/bin/env python3
"""Check the original first row and first macroblock of the next row with one CABAC start."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "native_row"))
import test_sony_native_row as row
from stage_row_cross import stage
from test_original_i16_ac import decode_ac
from test_original_i16_dc import SCAN_TO_RASTER
from test_original_i16_luma import BLOCK_COORDINATES, raster


CROSS_MB = 240
COUNT = CROSS_MB + 1
ROW_RECEIPT = HERE.parent / "native_row/sony-native-first-row.json"
STORE = HERE.parent / "row_neighbors/avc_i_row_neighbors.sv"


def cross_macroblock(cabac, previous, above):
    """Independent progressive Intra16 header and residuals with top available and left absent."""
    decide = cabac.decision
    row.require(decide(3 + (above["type"] != 0)) == 1 and cabac.terminate() == 0,
                "expected the actual first second-row Intra16 macroblock")
    luma = 15 * decide(6)
    chroma = 1 + decide(8) if decide(7) else 0
    mode = 2 * decide(9) + decide(10)
    chroma_mode = decide(64 + bool(above["chroma_mode"]))
    if chroma_mode:
        chroma_mode += decide(67)
        if chroma_mode == 2:
            chroma_mode += decide(67)
    delta = 0
    if decide(60 + bool(previous["delta"])):
        unary = 1
        while decide(62 if unary == 1 else 63):
            unary += 1
            row.require(unary <= 52, "invalid source QP delta")
        delta = (unary + 1) // 2 if unary & 1 else -(unary // 2)
    header = {"type": 1 + mode + 4 * chroma + 12 * bool(luma), "tx8": 0, "chroma_mode": chroma_mode,
              "modes": [0] * 16, "luma": luma, "chroma": chroma, "present": 1, "delta": delta,
              "qp": (previous["qp"] + delta) % 52, "cabac": cabac.position()}
    top = above["coded"]
    coded, blocks = {}, []

    def block(category, index, ctx, parameters, scan, exists):
        if exists:
            flag, mask, _, _, end, levels = decode_ac(cabac.trace, decide, cabac.bypass, ctx, parameters)
        else:
            flag, mask, end, levels = 0, 0, cabac.position(), [0] * 16
        blocks.append((category, index, flag, mask, end, raster(levels[:len(scan)], scan), scan))
        return flag

    block(0, 48, 86 + 2 * top.get("y_dc", 0), (105, 166, 227, 16), SCAN_TO_RASTER, True)
    for index, (x, y) in enumerate(BLOCK_COORDINATES):
        prior = coded[0, x - 1, y] if x else 1
        above_flag = coded[0, x, y - 1] if y else top[0, x, 3]
        coded[0, x, y] = block(1, index, 89 + prior + 2 * above_flag, (120, 181, 237, 15), SCAN_TO_RASTER[1:],
                                (luma >> (index // 4)) & 1)
    for plane in (1, 2):
        block(3, 48 + plane, 98 + 2 * top[plane, "dc"], (149, 210, 257, 4), range(4), chroma != 0)
    for plane in (1, 2):
        for index in range(4):
            x, y = index % 2, index // 2
            prior = coded[plane, x - 1, y] if x else 1
            above_flag = coded[plane, x, y - 1] if y else top[plane, x, 1]
            coded[plane, x, y] = block(4, 16 * plane + index, 101 + prior + 2 * above_flag,
                                        (152, 213, 266, 15), SCAN_TO_RASTER[1:], chroma == 2)
    return header, blocks


def append_cross_vector(args, work, manifest, expected, stock_frame, stock_entropy):
    row.MB_COLUMNS = CROSS_MB
    path, first_row = row.create_vectors(args, work, manifest, stock_entropy[:CROSS_MB], row.picture_pixels(stock_frame))
    source = json.loads(args.seams.read_text())[0]
    rbsp = row.original_nal(args.fixture, manifest, source)
    fields = args.syntax.read_text().splitlines()[0].split()
    tables, _ = row.source_tables(work / "src")
    rom = [int(value, 16) for value in re.findall(r"17'h([0-9a-f]{5})", row.TABLE.read_text())]
    cabac = row.Cabac(rbsp[int(fields[10]):], source["slice_qpy"], rom, runpy.run_path(str(row.REFERENCE)))
    above = predecessor = None
    for address in range(CROSS_MB):
        header = row.syntax(cabac, predecessor)
        _, header["coded"] = row.residual(cabac, header, predecessor, tables)
        row.require(cabac.terminate() == 0, "source row must continue")
        if address == 0:
            above = header
        predecessor = header
    row.require(cabac.position() == (expected["actual_consumed_cabac_bits"], expected["row_terminal_range"],
                                    expected["row_terminal_offset"]), "sealed first row CABAC boundary differs")
    header, blocks = cross_macroblock(cabac, predecessor, above)
    flag = cabac.terminate()
    row.compare_ffmpeg(header, blocks, flag, stock_entropy[-1], (0, CROSS_MB))

    image = stock_frame.read_bytes()
    width, height = row.WIDTH, row.HEIGHT
    chroma_width = width // 2
    chroma_start = width * height
    patch = bytes(image[(16 + y) * width + x] for y in range(16) for x in range(16))
    patch += bytes(image[chroma_start + plane * chroma_width * (height // 2) + (8 + y) * chroma_width + x]
                   for plane in (0, 1) for y in range(8) for x in range(8))
    with path.open("a") as vectors:
        print(0, *cabac.position(), patch.hex(), file=vectors)
    return path, {**first_row, "accepted_source_cross_macroblock": CROSS_MB,
                  "previous_mb_qp": predecessor["qp"], "previous_mb_delta": predecessor["delta"],
                  "cross_mb_type": header["type"], "cross_intra16_mode": (header["type"] - 1) % 4,
                  "cross_chroma_mode": header["chroma_mode"], "cross_qp": header["qp"],
                  "cross_qp_delta": header["delta"], "cross_actual_terminate_bin": flag,
                  "cross_actual_cabac_bits": cabac.position()[0], "cross_range": cabac.position()[1],
                  "cross_offset": cabac.position()[2], "cross_sample_sha256": sha256(patch).hexdigest(),
                  "cross_signed_levels_verified_against_stock": len(stock_entropy[-1]["levels"])}


def build(work, verilator):
    row.MB_COLUMNS = COUNT
    sources = row.stage_row_harness(work)
    sources = [source for source in sources if source.name != f"{row.ROW_TOP}.sv"]
    sources = stage(work, sources)
    sources += [STORE, HERE / f"{row.ROW_TOP}.sv"]
    lint = work / "cross-lint.vlt"
    lint.write_text('`verilator_config\n'
                    'lint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n'
                    'lint_off -rule UNUSEDSIGNAL -file "*/avc_i_row_cross_entropy.sv"\n'
                    'lint_off -rule UNUSEDSIGNAL -file "*/avc_uhd_i_row_cross_reconstruct.sv"\n'
                    'lint_off -rule UNUSEDSIGNAL -file "*/sony_native_row_pixels_tb.sv"\n')
    env = runpy.run_path(str(row.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "2",
                        "--Mdir", work / "obj", "--top-module", row.ROW_TOP, f"-I{row.CABAC}", lint, *sources],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=180)
    return work / "obj" / f"V{row.ROW_TOP}", {path.name: row.digest(path) for path in sources}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "native_row_work", "fixture", "headers", "seams", "syntax", "archive"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--jobs", type=int, default=6)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    baseline = json.loads(ROW_RECEIPT.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    row.require(row.digest(manifest_path) == baseline["packet_manifest_sha256"], "expected pinned first-picture manifest")
    stock_frame = args.native_row_work / "stock.i420"
    row.require(row.digest(stock_frame) == baseline["stock_pinned_full_i_picture_sha256"], "pinned stock picture differs")
    original = work / "au0-native.h264"
    original.write_bytes(row.read_access_unit(args.fixture, manifest))
    row.MB_COLUMNS = COUNT
    stock, ffmpeg_digest, sources = row.probe_row(args.archive, work, args.jobs, original)
    vectors, results = append_cross_vector(args, work, manifest, baseline, stock_frame, stock)
    binary, rtl = build(work, Path(shutil.which(args.verilator) or args.verilator).absolute())
    observations = []
    for gap in (0, 3):
        transcript = subprocess.check_output([binary, vectors, str(gap)], text=True, timeout=90)
        (work / f"gaps-{gap}.log").write_text(transcript)
        runs, count, samples, minimum, maximum = map(int, transcript.split())
        row.require((runs, count, samples) == (1, COUNT, COUNT * 384) and minimum == maximum,
                    "cross-row native simulation did not retire all pixels")
        observations.append({"gap_cycles": gap, "matched_macroblocks": count, "matched_samples": samples,
                             "actual_terminate_zeros": count, "model_cycles_through_last_pixels": maximum})
    receipt = {"scope": "Sony I slice from native CABAC bytes through the first Intra16 macroblock of the second row",
               "physical_hardware": False, "single_native_cabac_init": True, "native_row_store_live_writes": True,
               "first_row_receipt_sha256": row.digest(ROW_RECEIPT), "stock_probed_entropy_sha256": ffmpeg_digest,
               "ffmpeg_probe_sources_sha256": sources, "compiled_sources_sha256": rtl,
               **results, "observations": observations}
    destination = work / "sony-native-row-cross.json"
    destination.write_text(json.dumps(receipt, indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
