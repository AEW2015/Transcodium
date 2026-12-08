#!/usr/bin/env python3
"""Replay the original first AU4 row on the sealed native B decoder."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

from probe_au4_first_row import DETAIL, HERE, LAST, REPORT, audit, probe

LIVE = HERE.parent / "b_two_reference_live_direct"
sys.path.insert(0, str(LIVE))
import test_sony_au4_live_direct as live
from stage_au4_first_row import driver, entropy

BASE, THIRD = live.BASE, live.THIRD
SEALED = LIVE / "sony-b-au4-live-direct.json"
SOURCE = HERE / REPORT
PICTURE = 4


def build(args, prior):
    sources = {}
    directories = [args.live_work, *sorted(path for path in args.live_work.parent.iterdir() if path.is_dir())]
    for name, expected in prior["compiled_sources_sha256"].items():
        candidates = [*(path / name for path in directories), *sorted(BASE.AVC.rglob(name))]
        match = next((path for path in candidates if path.is_file() and audit.digest(path) == expected), None)
        audit.require(match is not None, f"missing sealed B prefix build source {name}")
        sources[name] = match.resolve()
    stages = [("sony_b_intra_tb.cpp", driver)]
    if not args.old_left_edge:
        stages.append(("pb_b_intra_replay_top.sv", entropy))
    for name, transform in stages:
        generated = args.work / name
        generated.write_text(transform(sources[name].read_text()))
        sources[name] = generated
    for name in ("b_intra_case.inc", "b_intra_predict.inc"):
        local = args.work / name
        shutil.copyfile(sources[name], local)
        sources[name] = local
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (args.work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", args.work / "obj", "--top-module", THIRD.TOP, f"-I{BASE.row.CABAC}", sources["lint.vlt"],
                        *(path for path in sources.values() if path.suffix in (".sv", ".cpp"))],
                       stdout=output, stderr=subprocess.STDOUT, env=env(verilator), check=True, timeout=240)
    return args.work / "obj" / f"V{THIRD.TOP}", {name: audit.digest(path) for name, path in sources.items()}


def motion_records(item, left, direct, horizontal, vertical):
    grid = item["NEXT_GRID"]
    audit.require(len(grid) == 16 and [cell[1] for cell in grid] == list(range(16)), "incomplete original motion grid")
    if direct:
        colocated = item["COLOCATED"]
        x, y = left["NEXT_GRID"][5][4:]
        zeroes = [not col[2] and not col[7] and col[8] == 0 and abs(col[9]) <= 1 and abs(col[10]) <= 1 for col in colocated]
        uniform = colocated[0][3] or all(zeroes) or not any(zeroes)
        audit.require(uniform or (x, y) == (0, 0), "original Direct needs per-quadrant inferred motion")
        zero = zeroes[0] if colocated[0][3] else all(zeroes)
        motion = [(0, 0, 0, 0) if zero else (0, 0, x, y)]
    else:
        motion = []
        for list_id, index, _, _, x, y, dx, dy in sorted(item["MVD"], key=lambda entry: entry[1]):
            audit.require(list_id == 0 and grid[index][4:] == [x + dx, y + dy], "native L0 signed MVD differs")
            motion.append((dx, dy, x + dx, y + dy))
    audit.require(len(motion) == (2 if horizontal or vertical else 1), "native rectangle count differs")
    for index, cell in enumerate(grid):
        part = index >> 3 if horizontal else (index >> 2) & 1 if vertical else 0
        audit.require(tuple(cell[4:]) == motion[part][2:], "native partition motion differs from its original grid")
    return motion


def colocated_vector(output, address, direct, case):
    if not direct:
        print(address, 0, *([0] * 6), file=output)
    else:
        record = case["COLOCATED"]
        print(address, 1, record[0][2], record[0][7], record[0][3], sum((part[8] == 0) << i for i, part in enumerate(record)),
              live.pack([part[9] for part in record]), live.pack([part[10] for part in record]), file=output)


def fixture(args, prior, report, records, picture):
    manifest = json.loads((args.fixture / "packet_manifest.json").read_text())
    first = picture["slices"][0]
    rbsp = BASE.row.original_nal(args.fixture, manifest, {"au": PICTURE, "first_mb": 0})
    payload = rbsp[first["cabac_rbsp_byte_offset"]:]
    audit.require(sha256(payload).hexdigest() == first["cabac_payload_sha256"], "original AU4 first VCL payload changed")
    _, _, weights, offsets = BASE.trace_sources(args.headers)
    entries = sorted((pos, val) for index, _, pos, val in BASE.expected_from_trace(args.headers)[2][2] if index == 3)
    matrices = (weights[2][7], bytes(value for _, value in entries), weights[2][4], weights[2][5])
    audit.require([sha256(matrix).hexdigest() for matrix in matrices] == prior["live_direct_expected"]["scaling_list_sha256"],
                  "native AU4 PPS2 scaling changed")
    original = args.live_work / "private-au4-mb0-through-mb1.txt"
    audit.require(audit.digest(original) == prior["live_direct_expected"]["vectors_sha256"], "sealed AU4 starter vectors changed")
    vectors, col = (args.work / name for name in ("private-au4-first-row-vectors.txt", "private-au3-colocated-row-zero.txt"))
    shutil.copyfile(original, vectors)
    expected = []
    with vectors.open("a") as output, col.open("x") as colocated:
        for address in range(args.last + 1):
            item = records[str(address)]
            mb, = item["NEXT_MB"]
            skipped, direct = map(bool, mb[:2])
            _, horizontal, vertical, grid = map(bool, mb[3:7])
            audit.require(not grid and not (direct and (horizontal or vertical)), f"unsupported original first-row topology at MB{address}")
            colocated_vector(colocated, address, direct, item)
            if address < 2:
                continue
            left = records[str(address - 1)]
            motion = motion_records(item, left, direct, horizontal, vertical)
            steps = {kind: value for kind, *value in item["CABAC"]}
            kind = 0 if direct else 4 if horizontal else 5 if vertical else 1
            direction = 4 if direct else 1
            type_contexts = 1 if skipped else 2 if direct else 7 if horizontal or vertical else 4
            cbp, tx, qp, delta = mb[7:11]
            l_chroma = left["NEXT_MB"][0][7] >> 4
            last_ctx = 81 + (l_chroma == 2) if cbp >> 4 else 77 + (l_chroma != 0)
            audit.require(steps["skip"][4] == 24 + (not left["NEXT_MB"][0][0]) and steps["terminate"][3] == 0,
                          f"original B-skip context or terminator changed at MB{address}")
            pred, recon = (b"".join(bytes.fromhex(value) for _, value in sorted(item[name]))
                           for name in ("PRED", "RECON"))
            ticket = report["macroblocks"][address]
            audit.require(ticket["address"] == address and sha256(recon).hexdigest() == ticket["stock_i420_mb_sha256"],
                          f"original stock reconstruction changed at MB{address}")
            updates = item.get("MVD_CONTEXT", [])
            print(PICTURE, 6, first["slice_qp_y"], first["initial_cabac_offset"], kind, direction,
                  *steps.get("type", steps["skip"])[:3], *steps.get("mvd", steps["skip"])[:3], *motion[0][2:],
                  payload[:8].hex(), pred.hex(), len(updates), file=output)
            for update in updates:
                print(*update, file=output)
            print(0, cbp, tx, qp, delta, *offsets[2], file=output)
            for phase in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*steps.get(phase, steps.get("cbp", steps["skip"]))[:3], file=output)
            print(*(matrix.hex() for matrix in matrices), recon.hex(), file=output)
            levels = {(PICTURE - 3, category, block, position): level
                      for category, block, position, level in item.get("LEVEL", [])}
            residual = BASE.block_references(levels, PICTURE - 3, cbp)
            for block in residual:
                print(*block, file=output)
            second = motion[1] if len(motion) == 2 else (0, 0, 0, 0)
            print(address, *motion[0][:2], *steps["skip"], last_ctx, type_contexts, 1, 1, 1, 1, 0, int(horizontal),
                  *second, int(vertical), 0, left["NEXT_MB"][0][8], *([0] * 8), file=output)
            expected.append({"address": address, "geometry": ticket["geometry"], "direct": direct, "skip": skipped,
                             "motion": motion, "residual_slots": len(residual), "mvd_context_updates": len(updates),
                             "terminate": steps["terminate"]})
    return vectors, col, expected


def replay(args, executable, vectors, colocated, expected, prior):
    results = []
    for gap in (0, 3):
        log = args.work / f"gaps-{gap}.log"
        with log.open("xb") as output:
            execution = subprocess.run([executable, args.au0, args.au3, str(gap), vectors, colocated, str(args.last + 1)],
                                       stdout=output, stderr=subprocess.STDOUT, timeout=180)
        transcript = log.read_bytes().splitlines()
        previous = args.live_work / f"gaps-{gap}.log"
        baseline = next(row for row in prior["observations"] if row["gap_cycles"] == gap)
        audit.require(audit.digest(previous) == baseline["verilator_log_sha256"] and
                      transcript[:5] == previous.read_bytes().splitlines(), f"row-zero replay changed sealed gap {gap} start")
        if args.old_left_edge:
            audit.require(execution.returncode != 0 and transcript[-1] == b"native AU4 MB 42: original signed MVD differs",
                          "old left-edge control failed away from the original vertical-to-Direct MB42 handoff")
            results.append({"gap_cycles": gap, "verified_through_mb": 41, "failed_mb": 42, "reason": transcript[-1].decode(),
                            "verilator_log_sha256": audit.digest(log)})
            continue
        if execution.returncode:
            raise ValueError(transcript[-1].decode())
        audit.require(len(transcript) == 2 * (args.last + 1) + 2, "incomplete native first-row transcript")
        fetches, clipped, tail, elapsed = 0, 0, 0, 0
        for index, source in enumerate(expected):
            tag, *values = transcript[5 + 2 * index].split()
            termination, *state = transcript[6 + 2 * index].split()
            au, handle, pixels, slots, mvd, reads, clamps, commits, *counters, cycles = map(int, values)
            audit.require((tag, termination) == (b"FIRST_ROW_MB", b"FIRST_ROW_END") and
                          (au, handle, pixels, slots, mvd) ==
                          (PICTURE, live.HANDLES[0], 384, source["residual_slots"], source["mvd_context_updates"]) and
                          list(map(int, state))[:5] == [source["address"] + 1, *source["terminate"]] and
                          len(counters) == 4 and (gap or not any(counters)),
                          f"native CBP, motion, or termination differs at MB{source['address']}")
            fetches += reads
            clipped += clamps
            tail += commits
            elapsed += cycles
        label, count, cycles = transcript[-1].split()
        audit.require(label == b"FIRST_ROW_TOTAL" and int(count) == args.last + 1 and int(cycles) > elapsed,
                      "missing native row-zero cycle accounting")
        results.append({"gap_cycles": gap, "stock_matched_i420_samples": int(count) * 384,
                        "model_cycles": int(cycles), "reference_fetches_after_mb1": fetches,
                        "clamped_fetches_after_mb1": clipped, "tail_context_updates_after_mb1": tail,
                        "final_terminate": list(map(int, transcript[-2].split()[1:])),
                        "verilator_log_sha256": audit.digest(log)})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "oracle", "fixture", "headers", "live_work", "au0", "au3"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--last", type=int, choices=range(2, LAST + 1), default=LAST)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--old-left-edge", action="store_true", help="verify that the sealed old motion tap fails at MB42")
    args = parser.parse_args()
    prior = json.loads(SEALED.read_text())
    report = json.loads((args.oracle / REPORT).read_text())
    detail = args.oracle / DETAIL
    source = json.loads(probe.SOURCE.read_text())
    refs = {str(au): audit.digest(path) for au, path in ((0, args.au0), (3, args.au3))}
    audit.require(audit.digest(args.live_work / SEALED.name) == audit.digest(SEALED) and
                  audit.digest(args.oracle / REPORT) == audit.digest(SOURCE) and
                  audit.digest(detail) == report["original_source_trace_details_sha256"] and
                  audit.digest(args.fixture / "packet_manifest.json") == source["packet_manifest_sha256"] and
                  refs == prior["reference_rasters_sha256"] and (not args.old_left_edge or args.last >= 42),
                  "expected sealed AU4 prefix, source records, exact RTL references, and selected original window")
    args.work.mkdir(mode=0o700, parents=True)
    records = json.loads(detail.read_text())
    vectors, colocated, expected = fixture(args, prior, report, records, source["pictures"][0])
    executable, compiled = build(args, prior)
    results = replay(args, executable, vectors, colocated, expected, prior)
    case = records["42"]
    edge = records["41"]["NEXT_GRID"]
    receipt = {"schema": "hawkeye-sony-au4-first-row-prefix-v1", "source_au": 4,
               "native_span": [0, args.last], "old_left_edge_control": args.old_left_edge, "reference_rasters_sha256": refs,
               "prior_live_rtl_sha256": audit.digest(SEALED), "source_oracle_sha256": audit.digest(SOURCE),
               "source_vectors_sha256": audit.digest(vectors), "colocated_inputs_sha256": audit.digest(colocated),
               "compiled_sources_sha256": compiled, "mode_counts": dict(Counter(
                   ("skip" if item["skip"] else "direct" if item["direct"] else item["geometry"])
                   for item in report["macroblocks"][:args.last + 1])),
               "mb42_source_edge": {"mb41_primary_qpel": edge[0][4:], "mb41_right_qpel": edge[5][4:],
                                    "mb42_spatial_direct_qpel": case["NEXT_GRID"][0][4:]},
               "observations": results,
               "integration_sources_sha256": {path.name: audit.digest(path) for path in
                                              (Path(__file__), HERE / "stage_au4_first_row.py")}}
    output = args.work / "sony-b-au4-first-row-rtl.json"
    output.write_text(json.dumps(receipt, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
