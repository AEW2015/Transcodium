#!/usr/bin/env python3
"""Replay original Sony P/B types through live signed MVD and the verified motion predictor."""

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
AVC = HERE.parents[2]
SYNTAX = AVC / "syntax"
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "motion")]
import sony_inter_prediction as source
from stage_mvd_replay import stage as stage_entropy
from stage_mvd_driver import stage as stage_driver
from test_sony_inter_motion_rtl import vectors as predictor_vectors

row = source.row
TOP = "sony_first_mvd_motion_tb"
ORACLE = HERE.parent / "sony-first-inter.json"
MOTION = HERE.parent / "motion/sony-inter-motion-rtl.json"


class CaptureUpdates:
    def __init__(self, decoder):
        self.decoder = decoder
        self.updates = []

    def decision(self, index):
        value = self.decoder.decision(index)
        self.updates.append((index, *self.decoder.contexts[index]))
        return value

    def bypass(self):
        return self.decoder.bypass()


def make_vectors(work, fixture, manifest, type_vectors, oracle, stock):
    payloads = {}
    for line in type_vectors.read_text().splitlines():
        fields = line.split()
        if tuple(map(int, fields[:2])) in {(1, 0), (3, 0)}:
            payloads[int(fields[0])] = fields
    samples = {}
    for line in stock.read_text().splitlines():
        au, _, _, hex_pixels = line.split()
        samples[int(au)] = hex_pixels
    tables = [int(value, 16) for value in re.findall(r"17'h([0-9a-f]{5})", row.TABLE.read_text())][512:1024]
    arithmetic = runpy.run_path(str(row.REFERENCE))
    path = work / "private-native-mvd-vectors.txt"
    evidence = []
    with path.open("x") as out:
        for case in oracle["cases"]:
            au = case["native_access_unit"]
            fields = payloads[au]
            row.require(int(fields[4]) == 0, "sample requires CABAC init model 0")
            native = row.original_nal(fixture, manifest, {"au": au, "first_mb": 0})
            pulse = bytes.fromhex(fields[-1])
            where = native[:64].find(pulse)
            row.require(where >= 0 and native[:64].find(pulse, where + 1) < 0,
                        "the previous arithmetic excerpt does not identify the original slice")
            cabac = row.Cabac(native[where:], int(fields[3]), tables, arithmetic)
            kind = case["slice_type"]
            bins = (11, 14, 15, 16) if kind == "P" else (24, 27, 30, 32)
            expected = (0, 0, 0, 0) if kind == "P" else (0, 1, 0, 1)
            row.require(cabac.initial == int(fields[5]) and
                        tuple(cabac.decision(index) for index in bins) == expected and
                        list(cabac.position()) == case["previously_verified_post_type_bits_range_offset"],
                        "independent original skip/type state differs")
            capture = CaptureUpdates(cabac)
            mv_x, mv_y = source.mvd(capture, 40), source.mvd(capture, 47)
            row.require((mv_x, mv_y) == (case["mv_x_qpel"], case["mv_y_qpel"]) and
                        list(cabac.position()) == case["actual_post_mvd_bits_range_offset"],
                        "independent original MVD state differs")
            print(au, int(fields[2]), int(fields[3]), cabac.initial, case["normalized_mb_type"],
                  1 if kind == "P" else 2, *case["previously_verified_post_type_bits_range_offset"],
                  *cabac.position(), mv_x, mv_y, pulse.hex(), samples[au], len(capture.updates), file=out)
            for update in capture.updates:
                print(*update, file=out)
            evidence.append({"native_au": au, "mv_x_qpel": mv_x, "mv_y_qpel": mv_y,
                             "cabac_payload_bytes": len(pulse),
                             "cabac_payload_sha256": sha256(pulse).hexdigest(),
                             "post_mvd_bits_range_offset": cabac.position(),
                             "committed_mvd_contexts": capture.updates})
    return path, evidence


def build(work, verilator):
    motion = HERE.parent / "motion"
    motion_receipt = json.loads(MOTION.read_text())["compiled_sources_sha256"]
    for name, expected in motion_receipt.items():
        row.require(row.digest(motion / name) == expected, f"sealed motion source differs: {name}")
    staged_entropy = stage_entropy(SYNTAX / "pb_mb_type_replay_top.sv", work)
    staged_driver = stage_driver(motion / "avc_uhd_inter_first_predict_tb.cpp", work)
    sources = [staged_entropy, staged_driver, HERE / "avc_cabac_mvd.sv", HERE / f"{TOP}.sv",
               SYNTAX / "native_first/avc_cabac_residual_context.sv", motion / "avc_uhd_inter_first_predict.sv"]
    sources += [SYNTAX / f"avc_cabac_{name}.sv" for name in ("mb_skip", "pb_mb_type", "sub_mb_type")]
    sources += [row.CABAC / f"avc_cabac_{name}.sv" for name in ("slice_feeder", "bin_decoder", "context_init", "context_rom")]
    env = runpy.run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "2",
                        "--Mdir", work / "obj", "--top-module", TOP, f"-I{row.CABAC}", *sources],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=180)
    includes = [row.CABAC / name for name in ("avc_cabac_tables.svh", "avc_cabac_context_420_table.svh")]
    return work / "obj" / f"V{TOP}", {path.name: row.digest(path) for path in sources + includes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "type_vectors", "source_oracle_work", "native_picture_work"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    oracle = json.loads(ORACLE.read_text())
    picture = json.loads(row.PICTURE_REFERENCE.read_text())
    manifest = args.fixture / "packet_manifest.json"
    row.require(row.digest(manifest) == picture["packet_manifest_sha256"] and
                row.digest(args.type_vectors) == oracle["original_mb_type_vectors_sha256"], "expected pinned original source metadata")
    frame = args.native_picture_work / "rtl-gaps-0.i420"
    row.require(row.digest(frame) == oracle["reference_rtl_i420_sha256"], "expected exact native RTL reference surface")
    sampled = predictor_vectors(work, args.source_oracle_work / "inter-probe.log", oracle)
    fixture, contexts = make_vectors(work, args.fixture, json.loads(manifest.read_text()), args.type_vectors,
                                     oracle, sampled)
    executable, compiled = build(work, Path(shutil.which(args.verilator) or args.verilator).absolute())
    observed = []
    for gaps in (0, 3):
        report = subprocess.check_output([executable, frame, fixture, str(gaps)], text=True, timeout=40)
        (work / f"gaps-{gaps}.log").write_text(report)
        results = [list(map(int, line.split())) for line in report.splitlines()]
        row.require(results == [[1, 384, len(contexts[0]["committed_mvd_contexts"]), 9728, 992],
                                [3, 384, len(contexts[1]["committed_mvd_contexts"]), 384, 0]],
                    "incomplete source CABAC, context, and motion integration")
        observed.append({"gap_cycles": gaps, "cases": [
            {"native_au": au, "matched_prediction_samples": matched, "mvd_context_updates": commits,
             "reference_fetches": fetches, "clamped_fetches": clamped}
            for au, matched, commits, fetches, clamped in results]})
    receipt = {"scope": "Original Sony P/B native byte windows through live CABAC skip, type, signed MVD and RTL motion prediction",
               "physical_hardware": False, "post_type_checkpoint_seeded_in_rtl": False, "inter_residuals_joined": False,
               "original_source_sha256": oracle["original_source_sha256"],
               "packet_manifest_sha256": row.digest(manifest), "original_mb_type_vectors_sha256": row.digest(args.type_vectors),
               "stock_source_oracle_sha256": row.digest(ORACLE), "sealed_motion_rtl_receipt_sha256": row.digest(MOTION),
               "native_reference_i420_sha256": row.digest(frame), "compiled_sources_sha256": compiled,
               "independent_context_checkpoints": contexts, "observations": observed}
    output = work / "sony-live-mvd-motion.json"
    output.write_text(json.dumps(receipt, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
