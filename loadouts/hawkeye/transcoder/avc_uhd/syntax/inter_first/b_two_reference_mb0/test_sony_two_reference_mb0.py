#!/usr/bin/env python3
"""Replay original coded MB0 in AU4 and AU5 using both native reference surfaces."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

from probe_sony_two_reference_mb0 import DETAIL, HERE, REPORT, SOURCE, audit
from stage_au4_au5_mb0 import stage

sys.path.insert(0, str(audit.au2.FIRST))
import test_sony_b_au2_first_vcl as first_rtl

BASE, THIRD = first_rtl.BASE, first_rtl.THIRD
PREVIOUS = audit.au2.FIRST / first_rtl.FULL
HANDLES = (0x2115, 0x3124)


def build(args, seal):
    direct = THIRD.RECT.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.first_work, args.reentry_work, args.prefix_work, args.third_work, args.luma4_work, args.span_work, args.intra_work,
              args.dispatch_work, args.raster_work, args.grid_work, THIRD.P_STAGE, THIRD.prior.INTER / "intra_chroma",
              direct.RECON, direct.NEXT, BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first", BASE.SYNTAX / "intra8_two_edges",
              BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC, THIRD.RECT.split.prior.QPEL, THIRD.RECT.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in seal["compiled_sources_sha256"].items():
        matches = [directory / name for directory in lookup if (directory / name).is_file() and audit.digest(directory / name) == expected]
        audit.require(matches, f"sealed AU2 RTL source differs: {name}")
        sources[name] = matches[0]
    staged = stage(sources, args.work)
    for path in staged:
        sources[path.name] = path
    for name in ("b_intra_case.inc", "b_intra_predict.inc", "lint.vlt"):
        shutil.copyfile(sources[name], args.work / name)
        sources[name] = args.work / name
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (args.work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1", "--Mdir", args.work / "obj",
                        "--top-module", THIRD.TOP, f"-I{BASE.row.CABAC}", sources["lint.vlt"],
                        *(path for path in sources.values() if path.suffix in (".sv", ".cpp"))], env=env(verilator),
                       stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    return args.work / "obj" / f"V{THIRD.TOP}", {name: audit.digest(path) for name, path in sources.items()}


def make_vector(args, manifest, headers, picture, observed, stock_case):
    au = picture["native_au"]
    source = picture["slices"][0]
    pps = source["pps_id"]
    _, _, weights, offsets = BASE.trace_sources(headers)
    entries = sorted((pos, val) for category, _, pos, val in BASE.expected_from_trace(headers)[pps][2] if category == 3)
    audit.require([index for index, _ in entries] == list(range(16)) and pps == 2, "native PPS2 inter4 scaling list changed")
    matrices = (weights[pps][7], bytes(val for _, val in entries), weights[pps][4], weights[pps][5])
    cbp, transform, qp, delta = observed["NEXT_MB"][0][7:11]
    steps = {kind: values for kind, *values in observed["CABAC"]}
    updates = observed["MVD_CONTEXT"]
    motion = []
    for item in observed["MVD"]:
        list_id, subblock, _, _, px, py, dx, dy = item
        expected = next(cell for cell in observed["NEXT_GRID"] if cell[1] == subblock)
        audit.require(expected == [list_id, subblock, 0, picture["native_references"][list_id]["ffmpeg_ref_poc"], px + dx, py + dy],
                      f"AU{au} encoded motion differs from the pinned reference manifest")
        motion.append((dx, dy, px + dx, py + dy))
    list_id, kind = (0, 1) if au == 4 else (1, 7)
    audit.require(len(motion) == (1 if au == 4 else 2) and all(cell[0] == list_id for cell in observed["NEXT_GRID"]) and
                  steps["skip"][3] == 0 and steps["skip"][4] == 24 and steps["terminate"][3] == 0,
                  f"expected native AU{au} coded MB0 shape, reference and zero terminator")
    rbsp = BASE.row.original_nal(args.fixture, manifest, {"au": au, "first_mb": 0})
    payload = rbsp[source["cabac_rbsp_byte_offset"]:]
    audit.require(len(payload) == source["cabac_payload_bytes"] and sha256(payload).hexdigest() == source["cabac_payload_sha256"],
                  f"original AU{au} CABAC bytes changed")
    pred = b"".join(bytes.fromhex(value) for _, value in sorted(observed["PRED"]))
    recon = b"".join(bytes.fromhex(value) for _, value in sorted(observed["RECON"]))
    audit.require(len(pred) == len(recon) == 384 and sha256(recon).hexdigest() == stock_case["coded_mb0_reconstruction_sha256"],
                  f"native AU{au} MB0 stock reconstruction changed")
    levels = {(au - 3, category, block, scan): val for category, block, scan, val in observed.get("LEVEL", [])}
    native_blocks = BASE.block_references(levels, au - 3, cbp)
    filepath = args.work / f"private-native-au{au}-mb0.txt"
    with filepath.open("x") as output:
        print(au, 6, source["slice_qp_y"], source["initial_cabac_offset"], kind, list_id + 1, *steps["type"][:3], *steps["mvd"][:3],
              *motion[0][2:], payload[:8].hex(), pred.hex(), len(updates), file=output)
        for update in updates:
            print(*update, file=output)
        print(len(payload) - 8, cbp, transform, qp, delta, *offsets[pps], file=output)
        for state in ("cbp", "tx", "qp", "residual", "terminate"):
            print(*steps.get(state, steps["cbp"])[:3], file=output)
        print(payload[8:].hex(), *(matrix.hex() for matrix in matrices), recon.hex(), file=output)
        for block in native_blocks:
            print(*block, file=output)
        second = motion[1] if len(motion) == 2 else (0, 0, 0, 0)
        print(0, *motion[0][:2], *steps["skip"], 81 if cbp >> 4 else 77, 4 if au == 4 else 7, 1, 1, 1, 1, 0,
              0, *second, int(au == 5), 0, 0, *([0] * 8), file=output)
    return filepath, {"native_au": au, "decoded_mb_type": kind, "reference_list": list_id, "reference_au": (0, 3)[list_id],
                      "expected_cabac_start": [0, 0, 0, 9, 510, source["initial_cabac_offset"]], "expected_terminate": steps["terminate"],
                      "motion_vectors_qpel": [list(record) for record in motion], "coded_block_pattern": cbp, "qp": qp,
                      "signed_nonzero_coefficients": len(levels), "expected_mvd_context_updates": len(updates),
                      "scaling_list_sha256": [sha256(item).hexdigest() for item in matrices],
                      "prediction_sha256": sha256(pred).hexdigest(), "stock_reconstruction_sha256": sha256(recon).hexdigest(),
                      "vectors_sha256": audit.digest(filepath)}


def verify_log(log, expected, gap):
    lines = log.read_bytes().splitlines()
    audit.require(len(lines) == 3, f"coded MB0 replay emitted an unexpected transcript in {log}")
    (start, *native_start), (name, *sample), (end, *native_end) = [line.split() for line in lines]
    values = list(map(int, sample))
    au, handle, pixels, slots, mvd, fetches, clips, tail, *stalls = values
    list_id = expected["reference_list"]
    audit.require((start, name, end) == (b"VCL_START", b"MB0", b"MB0_END") and
                  list(map(int, native_start)) == expected["expected_cabac_start"] and
                  list(map(int, native_end))[0:5] == [1, *expected["expected_terminate"]] and
                  (au, handle, pixels, slots, mvd) == (expected["native_au"], HANDLES[list_id], 384, 14, expected["expected_mvd_context_updates"]) and
                  len(stalls) == 4 and (all(stalls) if gap else not any(stalls)), f"coded native AU{au} RTL MB0 differs")
    return {"native_au": au, "gap_cycles": gap, "selected_reference_handle": handle, "stock_matched_samples": pixels,
            "coefficient_slots": slots, "mvd_context_updates": mvd, "reference_fetches": fetches, "clamped_fetches": clips,
            "tail_context_updates": tail, "native_terminate": list(map(int, native_end)), "verilator_log_sha256": audit.digest(log)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "oracle", "fixture", "headers", "au0", "au3", "first_work", "reentry_work", "prefix_work", "third_work", "grid_work",
                 "raster_work", "dispatch_work", "intra_work", "span_work", "luma4_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    source = json.loads(SOURCE.read_text())
    proof = json.loads((HERE / REPORT).read_text())
    original = json.loads(PREVIOUS.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    blocks_path = args.oracle / DETAIL
    refs = [audit.digest(args.au0), audit.digest(args.au3)]
    audit.require(audit.digest(args.oracle / REPORT) == audit.digest(HERE / REPORT) and audit.digest(blocks_path) == proof["detailed_trace_sha256"] and
                  audit.digest(SOURCE) == proof["prior_reference_source_sha256"] and audit.digest(manifest_path) == source["packet_manifest_sha256"] and
                  audit.digest(args.first_work / PREVIOUS.name) == audit.digest(PREVIOUS) and
                  all(refs == [ref["reference_i420_sha256"] for ref in item["native_references"]] for item in source["pictures"]),
                  "original AU4/AU5 source rows or pinned native AU0/AU3 surfaces changed")
    blocks = json.loads(blocks_path.read_text())
    vectors = [make_vector(args, manifest, args.headers, item, blocks[str(item["native_au"])]["0"], expected)
               for item, expected in zip(source["pictures"], proof["pictures"], strict=True)]
    executable, compiled = build(args, original)
    observations = []
    for vector, expected in vectors:
        for gap in (0, 3):
            log = args.work / f"au{expected['native_au']}-gap-{gap}.log"
            with log.open("xb") as output:
                subprocess.run([executable, args.au0, args.au3, str(gap), vector], stdout=output, stderr=subprocess.STDOUT, check=True, timeout=150)
            observations.append(verify_log(log, expected, gap))
    report = args.work / "sony-b-au4-au5-mb0-rtl.json"
    report.write_text(json.dumps({"physical_hardware": False, "native_first_macroblock": 0, "native_last_macroblock": 0,
                                  "native_references_i420_sha256": {"0": refs[0], "3": refs[1]}, "native_pps_id": 2,
                                  "prior_reference_source_sha256": audit.digest(SOURCE), "native_mb0_source_sha256": audit.digest(HERE / REPORT),
                                  "compiled_sources_sha256": compiled, "native_cases": [case for _, case in vectors], "observations": observations},
                                 indent=2) + "\n")
    print(report)


if __name__ == "__main__":
    main()
