#!/usr/bin/env python3
"""Replay original AU4 MB0 and MB1 on one CABAC and reconstructed-motion instance."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
MB0 = HERE.parent / "b_two_reference_mb0"
sys.path.insert(0, str(MB0))
from probe_sony_two_reference_mb0 import DETAIL, REPORT, SOURCE, audit
from test_sony_two_reference_mb0 import BASE, THIRD, HANDLES, verify_log as verify_mb0
from test_sony_two_reference_direct import RTL, pack
from stage_au4_live_direct import stage_driver, stage_entropy, stage_motion, stage_top


PREVIOUS = MB0 / "sony-b-au4-au5-mb0-rtl.json"
DIRECT_PROOF = MB0 / "sony-b-au4-au5-first-row-direct.json"


def build(args, seal):
    direct = THIRD.RECT.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.mb0_work, args.first_work, args.reentry_work, args.prefix_work, args.third_work, args.luma4_work, args.span_work,
              args.intra_work, args.dispatch_work, args.raster_work, args.grid_work, THIRD.P_STAGE, THIRD.prior.INTER / "intra_chroma",
              direct.RECON, direct.NEXT, BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first", BASE.SYNTAX / "intra8_two_edges",
              BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC, THIRD.RECT.split.prior.QPEL, THIRD.RECT.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, checksum in seal["compiled_sources_sha256"].items():
        matched = [directory / name for directory in lookup if (directory / name).is_file() and audit.digest(directory / name) == checksum]
        audit.require(matched, f"sealed coded MB0 RTL source differs: {name}")
        sources[name] = matched[0]
    for name, stage in (("pb_b_intra_replay_top.sv", stage_entropy), ("sony_b_intra_tb.sv", stage_top),
                        ("avc_cabac_b_l1_intra_motion.sv", stage_motion), ("sony_b_intra_tb.cpp", stage_driver)):
        sources[name] = stage(sources[name], args.work)
    for name in ("b_intra_case.inc", "b_intra_predict.inc", "lint.vlt"):
        shutil.copyfile(sources[name], args.work / name)
        sources[name] = args.work / name
    sources[RTL.name] = RTL
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (args.work / "rtl-build.log").open("wb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1", "--Mdir", args.work / "obj",
                        "--top-module", THIRD.TOP, f"-I{BASE.row.CABAC}", sources["lint.vlt"],
                        *(path for path in sources.values() if path.suffix in (".sv", ".cpp"))], env=env(verilator),
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=240)
    return args.work / "obj" / f"V{THIRD.TOP}", {name: audit.digest(path) for name, path in sources.items()}


def vectors(args, manifest, records, picture, previous, direct, source_trace):
    mb0 = previous["native_cases"][0]
    prior_path = args.mb0_work / "private-native-au4-mb0.txt"
    audit.require(mb0["native_au"] == 4 and audit.digest(prior_path) == mb0["vectors_sha256"], "sealed native coded AU4 MB0 stimulus changed")
    vcl = picture["slices"][0]
    rbsp = BASE.row.original_nal(args.fixture, manifest, {"au": 4, "first_mb": 0})
    payload = rbsp[vcl["cabac_rbsp_byte_offset"]:]
    audit.require(sha256(payload).hexdigest() == vcl["cabac_payload_sha256"] and len(payload) == vcl["cabac_payload_bytes"],
                  "original AU4 first VCL changed")
    item = records["4"]["1"]
    steps = {key: values for key, *values in item["CABAC"]}
    cbp, tx, qp, delta = item["NEXT_MB"][0][7:11]
    _, _, weights, offsets = BASE.trace_sources(args.headers)
    entries = sorted((pos, val) for category, _, pos, val in BASE.expected_from_trace(args.headers)[2][2] if category == 3)
    matrices = (weights[2][7], bytes(val for _, val in entries), weights[2][4], weights[2][5])
    hashes = [sha256(data).hexdigest() for data in matrices]
    pred = b"".join(bytes.fromhex(value) for _, value in sorted(item["PRED"]))
    recon = b"".join(bytes.fromhex(value) for _, value in sorted(item["RECON"]))
    x, y = direct["original_direct_qpel"]
    expected_poc = picture["native_references"][0]["ffmpeg_ref_poc"]
    audit.require((cbp, tx, qp, delta) == (6, 1, 21, -1) and hashes == mb0["scaling_list_sha256"] and
                  item["NEXT_GRID"] == [[0, index, 0, expected_poc, x, y] for index in range(16)] and
                  item["NEXT_GRID"] == source_trace["first_direct"]["result_motion_grid"] and item["COLOCATED"] == direct["colocated_records"] and
                  not item.get("MVD_CONTEXT") and steps["type"][:3] == steps["mvd"][:3] and steps["terminate"][3] == 0 and
                  len(pred) == len(recon) == 384, "native AU4 MB1 Direct or stock source configuration differs")
    levels = {(1, category, block, pos): val for category, block, pos, val in item["LEVEL"]}
    blocks = BASE.block_references(levels, 1, cbp)
    path = args.work / "private-au4-mb0-through-mb1.txt"
    shutil.copyfile(prior_path, path)
    with path.open("a") as output:
        print(4, 6, vcl["slice_qp_y"], vcl["initial_cabac_offset"], 0, 4, *steps["type"][:3], *steps["mvd"][:3],
              x, y, payload[:8].hex(), pred.hex(), 0, file=output)
        print(0, cbp, tx, qp, delta, *offsets[2], file=output)
        for state in ("cbp", "tx", "qp", "residual", "terminate"):
            print(*steps[state][:3], file=output)
        print(*(item.hex() for item in matrices), recon.hex(), file=output)
        for block in blocks:
            print(*block, file=output)
        print(1, 0, 0, *steps["skip"], 77, 2, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 1, *([0] * 8), file=output)
    col = direct["colocated_records"]
    metadata = args.work / "private-au3-colocated-mb1.txt"
    with metadata.open("x") as output:
        print(col[0][2], col[0][7], col[0][3], sum((part[8] == 0) << i for i, part in enumerate(col)),
              pack([part[9] for part in col]), pack([part[10] for part in col]), file=output)
    return path, metadata, {"coded_block_pattern": cbp, "qp": qp, "signed_nonzero_coefficients": len(levels), "motion_qpel": [x, y],
                            "stock_reconstruction_sha256": sha256(recon).hexdigest(), "prediction_sha256": sha256(pred).hexdigest(),
                            "expected_terminate": steps["terminate"], "separate_colocated_motion_sha256": audit.digest(metadata),
                            "vectors_sha256": audit.digest(path), "scaling_list_sha256": hashes, "native_cabac_sha256": sha256(payload).hexdigest()}


def replay(args, executable, path, colocated, previous, stock):
    result = []
    coded = previous["native_cases"][0]
    for original in previous["observations"]:
        if original["native_au"] != 4:
            continue
        gap = original["gap_cycles"]
        log = args.work / f"gaps-{gap}.log"
        with log.open("xb") as output:
            subprocess.run([executable, args.au0, args.au3, str(gap), path, colocated], stdout=output, stderr=subprocess.STDOUT,
                           check=True, timeout=120)
        lines = log.read_bytes().splitlines(keepends=True)
        baseline = args.work / f"prefix-gaps-{gap}.log"
        baseline.write_bytes(b"".join(lines[:3]))
        audit.require(verify_mb0(baseline, coded, gap) == original and len(lines) == 5, "live AU4 Direct changed the sealed native MB0 transcript")
        direct, *values = lines[3].split()
        end, *term = lines[4].split()
        au, handle, pixels, slots, mvd, accesses, clipped, tail, *stalls = map(int, values)
        terminal = list(map(int, term))
        audit.require((direct, end) == (b"LIVE_DIRECT", b"DIRECT_END") and (au, handle, pixels, slots, mvd) == (4, HANDLES[0], 384, 14, 0) and
                      terminal[:5] == [2, *stock["expected_terminate"]] and len(stalls) == 4 and (all(stalls) if gap else not any(stalls)),
                      "native AU4 MB1 RTL used the wrong reference, CABAC checkpoint, or backpressure behavior")
        result.append({"gap_cycles": gap, "stock_matched_i420_samples": 768, "coded_mb0": original,
                       "live_mb1": {"selected_reference_handle": handle, "reference_fetches": accesses, "clamped_fetches": clipped,
                                   "tail_context_updates": tail, "native_terminate": terminal, "residual_slots": slots,
                                   "mvd_context_updates": mvd, "actual_stall_counts": stalls}, "verilator_log_sha256": audit.digest(log)})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "oracle", "fixture", "headers", "au0", "au3", "mb0_work", "first_work", "reentry_work", "prefix_work", "third_work",
                 "grid_work", "raster_work", "dispatch_work", "intra_work", "span_work", "luma4_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    source = json.loads(SOURCE.read_text())
    previous = json.loads(PREVIOUS.read_text())
    proof = json.loads((MB0 / REPORT).read_text())
    direct = json.loads(DIRECT_PROOF.read_text())
    picture = source["pictures"][0]
    stock_trace = proof["pictures"][0]
    colocated = direct["directed_observations"][0]
    manifest_path = args.fixture / "packet_manifest.json"
    details = args.oracle / DETAIL
    refs = {"0": audit.digest(args.au0), "3": audit.digest(args.au3)}
    audit.require(audit.digest(args.oracle / REPORT) == audit.digest(MB0 / REPORT) and
                  audit.digest(details) == proof["detailed_trace_sha256"] and audit.digest(manifest_path) == source["packet_manifest_sha256"] and
                  audit.digest(args.mb0_work / PREVIOUS.name) == audit.digest(PREVIOUS) and refs == previous["native_references_i420_sha256"] and
                  picture["native_au"] == stock_trace["native_au"] == colocated["native_au"] == 4 and colocated["address"] == 1,
                  "expected sealed AU4 MB0, bounded Direct source, and pinned AU0/AU3 references")
    path, metadata, expected = vectors(args, json.loads(manifest_path.read_text()), json.loads(details.read_text()), picture, previous,
                                       colocated, stock_trace)
    executable, compiled = build(args, previous)
    observations = replay(args, executable, path, metadata, previous, expected)
    result = {"native_au": 4, "physical_hardware": False, "native_macroblock_span": [0, 1], "native_vcl_fully_consumed": False,
              "same_live_cabac_and_motion_state": True, "reference_rasters_sha256": refs, "native_pps_id": 2,
              "actual_au3_colocated_motion": colocated["colocated_records"], "direct_scope": "progressive first row with one left reference",
              "sealed_coded_mb0_rtl_sha256": audit.digest(PREVIOUS), "sealed_direct_source_sha256": audit.digest(MB0 / REPORT),
              "first_row_direct_unit_sha256": audit.digest(DIRECT_PROOF), "compiled_sources_sha256": compiled,
              "live_direct_expected": expected, "observations": observations}
    output = args.work / "sony-b-au4-live-direct.json"
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
