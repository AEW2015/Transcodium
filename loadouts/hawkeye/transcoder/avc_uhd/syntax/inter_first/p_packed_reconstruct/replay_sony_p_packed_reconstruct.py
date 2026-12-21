#!/usr/bin/env python3
"""Replay original Sony prediction beats and residual levels through joined RTL."""

import argparse
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
QPEL = HERE.parent / "qpel"
AVC = HERE.parents[2]
sys.path.insert(0, str(QPEL))
from replay_chroma4 import ADDRESSES, BASE, checked_source, fixture_arguments, stock_cases
from replay_p_groups import COMMON_RTL, SHAPES
from stage_inter_luma4 import stage_reconstruction
from stage_mvd_replay import change

TOP = "avc_uhd_p_packed_reconstruct"
RECONSTRUCTION = HERE.parent / "reconstruct" / "avc_uhd_inter_transform8_reconstruct.sv"
STAGED = HERE.parent / "p_inter_luma4"
PREDICTOR = (*COMMON_RTL, "avc_uhd_inter_p_packed_predict.sv", "avc_uhd_qpel_reference_window.sv")
WORKERS = ("avc_uhd_inverse_scale.sv", "avc_uhd_reconstruct_block.sv", "avc_uhd_i16_chroma_reconstruct.sv", "avc_uhd_dc_transform.sv")


def stage_worker(work):
    path = stage_reconstruction(RECONSTRUCTION, work)
    source = change(path.read_text(), "module avc_uhd_inter_transform8_reconstruct (",
                    "module avc_uhd_inter_packed_reconstruct_worker (")
    source = change(source, "    input  logic [7:0] prediction_pixel,\n",
                    "    input  logic [3:0][7:0] prediction_pixels,\n")
    source = change(source, """                    if (prediction_plane == 0)
                        prediction_y_pixels[{prediction_y, prediction_x}] <= prediction_pixel;
                    else
                        prediction_c_pixels[{prediction_plane[1], prediction_y[2:0], prediction_x[2:0]}] <= prediction_pixel;
""", """                    if (!prediction_error) begin
                        for (int lane = 0; lane < 4; ++lane) begin
                            if (prediction_plane == 0)
                                prediction_y_pixels[{prediction_y, prediction_x[3:2], 2'(lane)}] <= prediction_pixels[lane];
                            else
                                prediction_c_pixels[{prediction_plane[1], prediction_y[2:0], prediction_x[2], 2'(lane)}] <= prediction_pixels[lane];
                        end
                    end
""")
    source = change(source, "(prediction_valid && prediction_ready && prediction_error)) collect_failed <= 1;",
                    "(prediction_valid && prediction_ready && (prediction_error || prediction_x[1:0] != 0 ||\n"
                    "                    prediction_plane == 3 || (prediction_plane != 0 && (prediction_x[3] || prediction_y[3])))))\n"
                    "                    collect_failed <= 1;")
    staged = work / "avc_uhd_inter_packed_reconstruct_worker.sv"
    staged.write_text(source)
    path.unlink()
    return staged


def vectors(args, stock, inventory):
    work = args.work
    pps = inventory["slices"][0]["pps_id"]
    BASE.require({source["pps_id"] for source in inventory["slices"]} == {pps}, "original picture PPS changed across slices")
    _, _, scales, offsets = BASE.trace_sources(args.headers)
    entries = BASE.expected_from_trace(args.headers)[pps][2]
    matrix = sorted((position, value) for index, _, position, value in entries if index == 3)
    BASE.require([position for position, _ in matrix] == list(range(16)), "missing native inter luma4 weights")
    luma4 = bytes(value for _, value in matrix)
    fixture = work / "private-packed-reconstruction-vectors.txt"
    layouts = []
    with fixture.open("x") as output:
        print(scales[pps][7].hex(), luma4.hex(), scales[pps][4].hex(), scales[pps][5].hex(), *offsets[pps], file=output)
        for address, case in stock_cases(work, args.oracle_work / "p-raster-probe.log", stock, inventory,
                                         addresses=sorted((*ADDRESSES, 210))):
            qp = case["boundaries"]["qp"][3]
            fields = [16 * (address % 240), 16 * (address // 240), SHAPES[case["name"]], 7]
            fields.extend(component for part in case["motion"] for component in part[2:])
            transform4 = len(case["blocks"]) == 26
            print(*fields, qp, int(transform4), b"".join(case["recon"]).hex(), file=output)
            for _, _, *levels in case["blocks"]:
                print(*levels, file=output)
            layouts.append({"macroblock": address, "type": case["name"], "qp": qp, "cbp": case["cbp"],
                            "luma_transform4": transform4, "residual_slots": len(case["blocks"])})
    return fixture, layouts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    fixture_arguments(parser)
    parser.add_argument("--headers", type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--predictor-sources", type=lambda value: Path(value).resolve(), default=QPEL)
    parser.add_argument("--predictor-receipt", type=lambda value: Path(value).resolve(),
                        default=QPEL / "qpel-p-reference-beats-replay.json")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    stock, inventory, oracle = checked_source(args)
    fixture, layouts = vectors(args, stock, inventory)
    del stock
    predictor = tuple(args.predictor_sources / name for name in PREDICTOR)
    previous = json.loads(args.predictor_receipt.read_text())
    control_sources = all(BASE.digest(path) == previous["source_sha256"][path.name] for path in predictor)
    files = (*predictor, *(AVC / name for name in WORKERS), stage_worker(args.work),
             HERE.parent / "reconstruct" / "avc_uhd_inter_luma4_reconstruct.sv",
             STAGED / "avc_uhd_inter_luma4_chunks.sv", HERE / f"{TOP}.sv", HERE / "p_packed_reconstruct_tb.cpp")
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    environment = run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    lint = args.work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    with (args.work / "build.log").open("xb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "-j", "1", "-Wall", "--top-module", TOP,
                        "--Mdir", args.work / "obj", "-CFLAGS", f"-I{QPEL}", lint, *files], env=environment(verilator),
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=240)
    run = subprocess.run([args.work / "obj" / f"V{TOP}", args.reference, fixture], capture_output=True, text=True, timeout=90)
    (args.work / "reconstruct.log").write_text(run.stdout)
    BASE.require(run.returncode == 0, run.stderr.strip() or "packed reconstruction model exited with an error")
    observations = []
    for line in run.stdout.splitlines():
        gap, blocks, samples, chunks, cycles, y, cb, cr, reference_errors, entropy_errors, retries = map(int, line.split())
        BASE.require((blocks, samples, chunks) == (len(layouts), len(layouts) * 384, len(layouts) * 12) and
                     (reference_errors, entropy_errors, retries) == (1, 1, 2), "incomplete native reconstruction or recovery")
        observations.append({
            "configured_gap_cycles": gap, "native_macroblocks_reconstructed": blocks, "stock_yuv_samples_matched": samples,
            "accepted_reconstruction_chunks": chunks, "model_cycles": cycles, "reference_luma_beats": y,
            "reference_cb_beats": cb, "reference_cr_beats": cr, "reference_payload_bytes": (y + cb + cr) * 32,
            "reference_errors_drained": reference_errors, "entropy_errors_drained": entropy_errors,
            "retries_without_global_reset": retries,
        })
    BASE.require([result["configured_gap_cycles"] for result in observations] == [0, 3] and
                 {item["luma_transform4"] for item in layouts} == {False, True}, "missing stall or transform coverage")
    receipt = {
        "schema": "hawkeye-sony-p-packed-predict-residual-reconstruction-v1", "result": "PASS", "source_access_unit": 3,
        "predictor_sources_match_aligned_reference_receipt": control_sources,
        "predictor_aligned_reference_receipt_sha256": BASE.digest(args.predictor_receipt),
        "residual_source": "Original stock CABAC-traced quantizer and signed raster coefficient levels at the residual boundary",
        "reference_au0_i420_sha256": BASE.digest(args.reference), "stock_oracle": oracle, "stock_vectors_sha256": BASE.digest(fixture),
        "macroblocks": layouts, "observations": observations,
        "source_sha256": {path.name: BASE.digest(path) for path in (*files, RECONSTRUCTION, STAGED / "stage_inter_luma4.py",
                                                                  QPEL / "p_group_fixture.hpp", Path(__file__))},
    }
    path = args.work / "sony-p-packed-reconstruction.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n")
    print(path)


if __name__ == "__main__":
    main()
