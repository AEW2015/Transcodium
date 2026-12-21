#!/usr/bin/env python3
"""Check live native Sony reconstruction through the first second-row Intra8."""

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
AVC = HERE.parents[1]
sys.path[:0] = [str(HERE.parent / name) for name in ("native_row", "native_row_cross", "intra8_two_edges")]
import test_sony_native_row as row
import source_second_row
import stage_live_i8
import stage_row_cross
import test_sony_intra8_two_edges as component


COUNT = 254
CROSS = HERE.parent / "native_row_cross"
ROW_RECEIPT = HERE.parent / "native_row/sony-native-first-row.json"
INTRA8_RECEIPT = HERE.parent / "intra8_two_edges/sony-intra8-two-edges.json"


def frame_mb(frame, x, y):
    width, height = row.WIDTH, row.HEIGHT
    cb_start = width * height
    chroma_width = width // 2
    return bytes(frame[(16*y + v) * width + 16*x + u] for v in range(16) for u in range(16)) + bytes(
        frame[cb_start + plane * chroma_width * (height//2) + (8*y + v)*chroma_width + 8*x + u]
        for plane in (0,1) for v in range(8) for u in range(8))


def expected_vectors(args, work, stock, manifest, trace):
    row.MB_COLUMNS = 240
    path, previous_row = row.create_vectors(args, work, manifest, trace[:240], row.picture_pixels(stock))
    source = json.loads(args.seams.read_text())[0]
    fields = args.syntax.read_text().splitlines()[0].split()
    compressed = row.original_nal(args.fixture, manifest, source)
    tables, _ = row.source_tables(work / "src")
    rom = [int(value, 16) for value in re.findall(r"17'h([0-9a-f]{5})", row.TABLE.read_text())]
    cabac = row.Cabac(compressed[int(fields[10]):], source["slice_qpy"], rom, runpy.run_path(str(row.REFERENCE)))
    previous = None
    above = []
    image = stock.read_bytes()
    result = []
    expected_sha = sha256()
    last_block_sha = None
    with path.open("a") as vectors:
        for address in range(COUNT):
            if address < 240:
                mb = row.syntax(cabac, previous)
                _, mb["coded"] = row.residual(cabac, mb, previous, tables)
                above.append(mb)
                row.require(cabac.terminate() == 0, "unexpected first-row terminate bin")
            else:
                x = address - 240
                left = previous if x else None
                mb = source_second_row.syntax(cabac, previous, left, above[x])
                blocks, mb["coded"] = source_second_row.residual(cabac, mb, left, above[x], tables)
                end = cabac.terminate()
                row.compare_ffmpeg(mb, blocks, end, trace[address], (0, address))
                patch = frame_mb(image, x, 1)
                print(mb["tx8"], *cabac.position(), patch.hex(), file=vectors)
                expected_sha.update(patch)
                result.append((address, mb["type"], mb["tx8"], mb["qp"], mb["delta"], len(trace[address]["levels"])))
                last_block_sha = sha256(patch).hexdigest()
            previous = mb
    row.require(result[-1][:3] == (253, 0, 1) and all(kind and not tx for _, kind, tx, *_ in result[:-1]),
                "the live window does not end on the first actual I8 transition")
    return path, {"first_row_stock_luma_and_chroma_sha256": previous_row["stock_and_rtl_row_i420_mb_order_sha256"],
                  "second_row_stock_luma_and_chroma_sha256": expected_sha.hexdigest(),
                  "first_second_row_intra8_samples_sha256": last_block_sha,
                  "original_second_row_blocks": [
                      {"address": address, "type": kind, "intra8": bool(tx), "qp": qp, "qp_delta": delta,
                       "nonzero_levels_checked_by_software": levels}
                      for address, kind, tx, qp, delta, levels in result],
                  "ending_cabac_bits": cabac.position()[0], "ending_range": cabac.position()[1],
                  "ending_offset": cabac.position()[2]}


def build(work, verilator, jobs=2):
    sealed = json.loads((CROSS / "sony-native-row-cross.json").read_text())["compiled_sources_sha256"]
    row.MB_COLUMNS = COUNT
    sources = row.stage_row_harness(work)
    selected = []
    for source in sources:
        if source.name == f"{row.ROW_TOP}.sv":
            baseline = CROSS / source.name
            row.require(row.digest(baseline) == sealed[baseline.name], "sealed cross-row wiring differs")
            source.write_text(stage_live_i8.connection(baseline, COUNT))
        elif source.name == "avc_i_first_mb_entropy.sv":
            generated = work / "avc_i_row_cross_entropy.sv"
            generated.write_text(stage_row_cross.entropy_source(source))
            row.require(row.digest(generated) == sealed[generated.name], "sealed cross-row entropy differs")
            source = generated
        elif source == component.LEFT:
            source = component.stage_controller(work, source)
        elif source.name == "avc_uhd_i_pair_reconstruct.sv":
            generated = work / "avc_uhd_i_live_i8_reconstruct.sv"
            generated.write_text(stage_live_i8.pixels(source))
            source = generated
        selected.append(source)
    selected += [HERE / "avc_uhd_prediction_blocks.sv", HERE.parent / "row_neighbors/avc_i_row_neighbors.sv",
                 HERE.parent / "intra8_two_edges/avc_uhd_intra8_block_edges.sv",
                 AVC / "avc_uhd_intra16_predict.sv", AVC / "avc_uhd_chroma_intra_predict.sv"]
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\n'
                    'lint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n'
                    'lint_off -rule UNUSEDSIGNAL -file "*/avc_i_row_cross_entropy.sv"\n'
                    'lint_off -rule UNUSEDSIGNAL -file "*/avc_uhd_i_live_i8_reconstruct.sv"\n'
                    'lint_off -rule UNUSEDSIGNAL -file "*/sony_native_row_pixels_tb.sv"\n')
    env = runpy.run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", str(jobs),
                        "--Mdir", work / "obj", "--top-module", row.ROW_TOP, f"-I{row.CABAC}", lint, *selected],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=180)
    return work / "obj" / f"V{row.ROW_TOP}", {path.name: row.digest(path) for path in selected}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "native_row_work", "intra8_work", "fixture", "headers", "seams", "syntax"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    pinned = json.loads(ROW_RECEIPT.read_text())
    i8 = json.loads(INTRA8_RECEIPT.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    row.require(row.digest(manifest_path) == pinned["packet_manifest_sha256"], "first-picture packet digest differs")
    manifest = json.loads(manifest_path.read_text())
    stock = args.native_row_work / "stock.i420"
    trace_file = args.intra8_work / "ffmpeg-row-normalized.json"
    row.require(row.digest(stock) == pinned["stock_pinned_full_i_picture_sha256"] and
                row.digest(trace_file) == i8["stock_probe_entropy_sha256"], "expected sealed original stock oracles")
    row.require(row.digest(args.headers) == i8["source_trace_headers_sha256"], "expected original headers")
    ffmpeg_tree = args.intra8_work / "src"
    row.require(row.digest(ffmpeg_tree / "libavcodec/h264_cabac.c") == i8["ffmpeg_probe_sources_sha256"]["h264_cabac.c"],
                "expected exact pinned FFmpeg probe sources")
    (work / "src").symlink_to(ffmpeg_tree.resolve(), target_is_directory=True)
    vectors, expected = expected_vectors(args, work, stock, manifest, json.loads(trace_file.read_text()))
    binary, sources = build(work, Path(shutil.which(args.verilator) or args.verilator).absolute())
    observations = []
    for gap in (0, 3):
        report = subprocess.check_output([binary, vectors, str(gap)], text=True, timeout=90)
        (work / f"gaps-{gap}.log").write_text(report)
        runs, count, samples, minimum, maximum = map(int, report.split())
        row.require((runs, count, samples) == (1, COUNT, COUNT * 384) and minimum == maximum,
                    "native I8 integration did not complete the bounded source window")
        observations.append({"gap_cycles": gap, "matched_macroblocks": count, "matched_i420_samples": samples,
                             "actual_zero_terminate_bins": count, "model_cycles_through_pixels": maximum})
    receipt = {"scope": "Sony first I slice continuous native entropy and I420 RTL through original second-row MB253",
               "physical_hardware": False, "single_native_cabac_start": True, "stock_pixels_fed_to_rtl": False,
               "source_intra8_receipt_sha256": row.digest(INTRA8_RECEIPT), "source_first_row_receipt_sha256": row.digest(ROW_RECEIPT),
               "stock_coefficients_and_modes_sha256": row.digest(trace_file), "compiled_sources_sha256": sources,
               **expected, "observations": observations}
    result = work / "sony-native-live-i8.json"
    result.write_text(json.dumps(receipt, indent=2) + "\n")
    print(result)


if __name__ == "__main__":
    main()
