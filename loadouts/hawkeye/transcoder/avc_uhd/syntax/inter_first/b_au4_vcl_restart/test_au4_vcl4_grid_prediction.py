#!/usr/bin/env python3
"""Verify the packed predictor at the first original L0 B_8x8 macroblock in AU4 VCL4."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess

from probe_au4_vcl3 import EXTENSION, VCL2_START, VCL2_LAST, audit, probe
from replay_au4_packed_reference import AVC, HERE, PACKED_PROOF, PACKED_RTL, SOURCE_NAME, change, digest, require, source_map


MB = 13806
QPEL = HERE.parent / "qpel"
TOP = "avc_uhd_inter_p_packed_predict"
RESULT = "sony-b-au4-vcl4-grid-prediction.json"


def source_case(args, checkpoint):
    source = args.output / "src"
    prefix = args.reference / "private-original-au0-through-au5.h264"
    extension = json.loads(EXTENSION.read_text())
    previous = json.loads((HERE / SOURCE_NAME).read_text())
    require(digest(prefix) == extension["original_six_access_units_sha256"] and
            digest(args.oracle / SOURCE_NAME) == digest(HERE / SOURCE_NAME), "original six-AU prefix or VCL2 probe changed")
    shutil.copytree(args.oracle / "src", source)
    coord = audit.au2.ADDRESS
    old = f"(sl->poc_lsb == 1 && {coord} >= {VCL2_START} && {coord} <= {VCL2_LAST})"
    new = f"(sl->poc_lsb == 1 && {coord} == {MB})"
    source_hashes = {}
    for name, expected in previous["source_taps_sha256"].items():
        file = source / "libavcodec" / name
        require(digest(file) == expected, f"VCL2 probe source changed at {name}")
        text = file.read_text()
        require(old in text, f"VCL2 trace guard absent at {name}")
        file.write_text(text.replace(old, new))
        source_hashes[name] = digest(file)
    audit.au2.BASE.command(["make", "-j1"], source, args.output / "ffmpeg-build.log")
    trace = args.output / "private-original-mb13806.log"
    audit.au2.BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                            "-f", "h264", "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], args.output, trace)
    records = probe.details(trace)[4]
    require(list(records) == [MB], "unexpected source macroblock trace range")
    case = records[MB]
    recon = {plane: sha256(bytes.fromhex(value)).hexdigest()
             for plane, (_, value) in zip(("Y", "Cb", "Cr"), sorted(case["RECON"]), strict=True)}
    require(recon == checkpoint["stock_reconstructed_plane_sha256"] and
            {name: values for name, *values in case["CABAC"]} == checkpoint["cabac"] and
            case["SLICE_SUB"] == checkpoint["native_subparts"], "source grid or stock reconstruction checkpoint changed")
    cells = {(list_id, cell, index, poc): (x, y) for list_id, cell, index, poc, x, y in case["NEXT_GRID"]}
    require(len(cells) == 16, "incomplete original grid motion trace")
    motion = []
    for part in range(4):
        key = (0, 4 * part, 0, 65536)
        vector = cells[key]
        require(all(cells[(0, 4 * part + item, 0, 65536)] == vector for item in range(4)),
                "expected one whole L0 8x8 subpartition")
        motion.extend(vector)
    predictions = [bytes.fromhex(value) for _, value in sorted(case["PRED"])]
    require(tuple(map(len, predictions)) == (256, 64, 64), "incomplete stock prediction")
    stimulus = args.output / "private-grid-prediction.txt"
    stimulus.write_text(" ".join(map(str, (16 * (MB % 240), 16 * (MB // 240), 3, 7, *motion, b"".join(predictions).hex()))) + "\n")
    return stimulus, source_hashes, [motion[start:start+2] for start in range(0, 8, 2)], predictions


def build_and_predict(args, stimulus):
    proof = json.loads((QPEL / PACKED_PROOF).read_text())
    require(digest(args.donor / PACKED_PROOF) == digest(QPEL / PACKED_PROOF), "packed predictor receipt changed")
    sources = [args.donor / name for name in PACKED_RTL]
    driver, include = (QPEL / name for name in ("p_packed_prediction_tb.cpp", "p_group_fixture.hpp"))
    require(all(digest(path) == proof["source_sha256"][path.name] for path in [*sources, driver, include]),
            "packed RTL or harness differs from the proven four-credit source")
    staged = args.output / driver.name
    staged.write_text(change(driver.read_text(), "blocks.at(1)", "blocks.at(0)"))
    helper = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = helper["resolve_tool"](args.verilator)
    obj = args.output / "obj"
    with (args.output / "verilator-build.log").open("xb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "-j", "1", "-Wall", "--top-module", TOP,
                        "--Mdir", obj, "-GSELECTIVE_TAPS=1'b1", "-GMAX_OUTSTANDING=4", "-CFLAGS", f"-I{QPEL}",
                        *sources, staged], env=helper["verilator_environment"](verilator),
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=120)
    trace = subprocess.check_output([obj / f"V{TOP}", args.au0, stimulus], text=True, timeout=30)
    (args.output / "predictor.log").write_text(trace)
    replay = {}
    for line in trace.splitlines():
        mode, *fields = line.split()
        groups, cycles, luma, cb, cr, peak = map(int, fields)
        replay[mode] = {"groups": groups, "cycles": cycles, "aligned_32_byte_beats": [luma, cb, cr], "peak_credits": peak}
    require(set(replay) == {"A", "B", "F", "R", "I"} and replay["A"]["groups"] == replay["B"]["groups"] == 96 and
            replay["A"]["aligned_32_byte_beats"] == replay["B"]["aligned_32_byte_beats"],
            "incomplete exact packed source prediction")
    return replay, {path.name: digest(path) for path in [*sources, staged, include]}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("output", "oracle", "reference", "archive", "donor", "au0"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    checkpoint = json.loads(EXTENSION.read_text())["pictures"][0]["checkpoints"]["first_coded_grid"]
    previous = HERE / "sony-b-au4-vcl3-sparse-reconstruction.json"
    control = HERE / "sony-b-au4-vcl-restart-rtl.json"
    require(checkpoint["mb_address"] == MB and digest(args.au0) == json.loads(previous.read_text())["reference_rasters_sha256"]["0"],
            "expected exact VCL4 landmark and pinned AU0 source surface")
    entropy = source_map(args.archive, json.loads(control.read_text()))["pb_b_intra_replay_top.sv"]
    text = entropy.read_text()
    require("single_active_l1 && unweighted && sub_types == 16'h2222" in text and "sub_modes == 12'h492" in text and
            "rectangular_start && coded_uses_l0 ? slice_l0_handle : slice_l1_handle" in text,
            "sealed native B grid admission or L0 routing changed")
    args.output.mkdir(mode=0o700)
    stimulus, source_taps, motion, predictions = source_case(args, checkpoint)
    replay, predictor_sources = build_and_predict(args, stimulus)
    result = {"schema": "hawkeye-sony-au4-vcl4-l0-grid-prediction-v1", "physical": False, "source_au": 4,
              "vcl_number": 4, "mb_address": MB, "source_extension_sha256": digest(EXTENSION),
              "original_cabac_payload_sha256": checkpoint["slice_cabac_payload_sha256"], "source_taps_sha256": source_taps,
              "native_subtypes": [item[1] for item in checkpoint["native_subparts"]],
              "required_packed_sub_types": "0x1111", "required_packed_sub_modes": "0x249", "required_active_list": 0,
              "sealed_entropy_source_sha256": digest(entropy), "sealed_admitted_sub_types": "0x2222",
              "sealed_admitted_sub_modes": "0x492", "sealed_grid_routes_to_list": 1, "native_joined_replay": False,
              "motion_qpel": motion, "prediction_plane_sha256": [sha256(plane).hexdigest() for plane in predictions],
              "reference_i420_sha256": digest(args.au0), "prediction_samples_per_schedule": 384,
              "fixture_sha256": digest(stimulus), "compiled_sources_sha256": predictor_sources, "replay": replay}
    (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")
    print(args.output / RESULT)


if __name__ == "__main__":
    main()
