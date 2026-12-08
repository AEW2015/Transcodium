#!/usr/bin/env python3
"""Replay AU4's second native row while checking the retained spatial candidates."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from probe_au4_second_row import DETAIL, FIRST, HERE, LAST, REPORT, audit, probe
from test_au4_first_row import BASE, PICTURE, THIRD, colocated_vector, motion_records
import stage_au4_second_row as stage


SOURCE = HERE / REPORT
PRIOR = FIRST / "sony-b-au4-first-row-rtl.json"
MONITOR = HERE / "au4_raster_direct_trace.sv"
COLUMNS = 240


def build(args, prior):
    directories = [args.first_work, *sorted(path for path in args.first_work.parent.iterdir() if path.is_dir())]
    sources = {}
    for name, expected in prior["compiled_sources_sha256"].items():
        inputs = [*(path / name for path in directories), *sorted(BASE.AVC.rglob(name))]
        path = next((path for path in inputs if path.is_file() and audit.digest(path) == expected), None)
        audit.require(path is not None, f"missing sealed first-row source {name}")
        sources[name] = path.resolve()
    for name, operation in (("pb_b_intra_replay_top.sv", stage.entropy), ("sony_b_intra_tb.sv", stage.top),
                            ("avc_cabac_b_l1_intra_motion.sv", stage.motion),
                            ("avc_uhd_b_first_row_direct.sv", stage.colocated), ("sony_b_intra_tb.cpp", stage.driver)):
        local = args.work / name
        local.write_text(operation(sources[name].read_text()))
        sources[name] = local
    for name in ("b_intra_case.inc", "b_intra_predict.inc"):
        local = args.work / name
        shutil.copyfile(sources[name], local)
        sources[name] = local
    sources[MONITOR.name] = MONITOR
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (args.work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", args.work / "obj", "--top-module", THIRD.TOP, f"-I{BASE.row.CABAC}", sources["lint.vlt"],
                        *(path for path in sources.values() if path.suffix in (".sv", ".cpp"))],
                       stdout=output, stderr=subprocess.STDOUT, env=env(verilator), check=True, timeout=240)
    return args.work / "obj" / f"V{THIRD.TOP}", {name: audit.digest(path) for name, path in sources.items()}


def original_direct(case):
    candidates = [(ref, x, y) for list_id, _, ref, x, y in case["RASTER_DIRECT"] if list_id == 0]
    audit.require(len(candidates) == 4 and all(ref in (0, -1, -2) for ref, _, _ in candidates),
                  "expected original single-L0 spatial candidates")
    a, b, top_right, top_left = candidates
    fallback = top_right[0] == -2
    c = top_left if fallback else top_right
    neighbors = [(ref == 0, x if ref == 0 else 0, y if ref == 0 else 0) for ref, x, y in (a, b, c)]
    present = [(x, y) for valid, x, y in neighbors if valid]
    audit.require(present, "native raster Direct has no eligible L0 candidate")
    motion = present[0] if len(present) == 1 else tuple(sorted(neighbor[axis] for neighbor in neighbors)[1] for axis in (1, 2))
    colocated = case["COLOCATED"]
    zeroes = [not part[2] and not part[7] and part[8] == 0 and abs(part[9]) <= 1 and abs(part[10]) <= 1
              for part in colocated]
    uniform = colocated[0][3] or not any(zeroes) or all(zeroes)
    zero = zeroes[0] if colocated[0][3] else all(zeroes)
    audit.require(uniform or motion == (0, 0), "original raster Direct requires nonuniform 8x8 motion")
    if zero:
        motion = (0, 0)
    return [(0, 0, *motion)], neighbors, fallback


def fixture(args, prior, report, records, picture):
    manifest = json.loads((args.fixture / "packet_manifest.json").read_text())
    source = picture["slices"][0]
    rbsp = BASE.row.original_nal(args.fixture, manifest, {"au": PICTURE, "first_mb": 0})
    payload = rbsp[source["cabac_rbsp_byte_offset"]:]
    audit.require(sha256(payload).hexdigest() == source["cabac_payload_sha256"], "original first VCL bytes changed")
    _, _, weights, offsets = BASE.trace_sources(args.headers)
    entries = sorted((pos, val) for index, _, pos, val in BASE.expected_from_trace(args.headers)[2][2] if index == 3)
    matrices = (weights[2][7], bytes(value for _, value in entries), weights[2][4], weights[2][5])
    vector_name, col_name = "private-au4-first-row-vectors.txt", "private-au3-colocated-row-zero.txt"
    start_vectors, start_cols = args.first_work / vector_name, args.first_work / col_name
    audit.require(audit.digest(start_vectors) == prior["source_vectors_sha256"] and
                  audit.digest(start_cols) == prior["colocated_inputs_sha256"], "sealed first-row stimulus changed")
    vectors, colocated = args.work / "private-au4-two-rows-vectors.txt", args.work / "private-au3-colocated-two-rows.txt"
    shutil.copyfile(start_vectors, vectors)
    shutil.copyfile(start_cols, colocated)
    expected = []
    with vectors.open("a") as output, colocated.open("a") as mesa:
        for address in range(COLUMNS, args.last + 1):
            item = records[str(address)]
            mb, = item["NEXT_MB"]
            skipped, direct = map(bool, mb[:2])
            _, horizontal, vertical, grid = map(bool, mb[3:7])
            audit.require(not grid and not (direct and (horizontal or vertical)), f"unsupported native topology at MB{address}")
            colocated_vector(mesa, address, direct, item)
            neighbors, fallback = None, False
            if direct:
                motion, neighbors, fallback = original_direct(item)
                audit.require(all(tuple(cell[4:]) == motion[0][2:] for cell in item["NEXT_GRID"]),
                              f"original spatial prediction differs at MB{address}")
            else:
                motion = motion_records(item, None, False, horizontal, vertical)
            steps = {kind: value for kind, *value in item["CABAC"]}
            kind = 0 if direct else 4 if horizontal else 5 if vertical else 1
            direction = 4 if direct else 1
            type_contexts = 1 if skipped else 2 if direct else 7 if horizontal or vertical else 4
            cbp, tx, qp, delta = mb[7:11]
            above = records[str(address - COLUMNS)]["NEXT_MB"][0]
            adjacent = [above] if address % COLUMNS == 0 else [records[str(address - 1)]["NEXT_MB"][0], above]
            l_chroma, t_chroma = (0, above[7] >> 4) if len(adjacent) == 1 else (adjacent[0][7] >> 4, above[7] >> 4)
            last_ctx = 81 + (l_chroma == 2) + 2 * (t_chroma == 2) if cbp >> 4 else 77 + (l_chroma != 0) + 2 * (t_chroma != 0)
            audit.require(steps["skip"][4] == 24 + sum(not edge[0] for edge in adjacent) and steps["terminate"][3] == 0,
                          f"original B-skip context or terminate differs at MB{address}")
            pred, recon = (b"".join(bytes.fromhex(value) for _, value in sorted(item[name]))
                           for name in ("PRED", "RECON"))
            ticket = report["macroblocks"][address - COLUMNS]
            audit.require(ticket["address"] == address and sha256(recon).hexdigest() == ticket["stock_i420_mb_sha256"],
                          f"stock reconstruction changed at MB{address}")
            updates = item.get("MVD_CONTEXT", [])
            print(PICTURE, 6, source["slice_qp_y"], source["initial_cabac_offset"], kind, direction,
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
                  *second, int(vertical), 0, sum(edge[8] for edge in adjacent), *([0] * 8), file=output)
            expected.append({"address": address, "geometry": ticket["geometry"], "direct": direct, "skip": skipped,
                             "motion": motion, "neighbors": neighbors, "diagonal_fallback": fallback,
                             "mvd_context_updates": len(updates), "residual_slots": len(residual), "terminate": steps["terminate"]})
    return vectors, colocated, expected


def check_neighbors(path, expected):
    direct = [source for source in expected if source["direct"]]
    for line, target in zip(path.read_text().splitlines(), direct, strict=True):
        address, *values, fallback = map(int, line.split())
        observed = []
        for part in range(3):
            valid, list_l1, x, y = values[part * 4:part * 4 + 4]
            audit.require(not (valid and list_l1), f"raster Direct selected an L1 candidate at MB{address}")
            observed.append((bool(valid), x if valid else 0, y if valid else 0))
        audit.require(address == target["address"] and observed == target["neighbors"] and
                      fallback == target["diagonal_fallback"], f"genuine spatial neighbor trace differs at MB{address}")
    return len(direct)


def replay(args, executable, vectors, colocated, expected, first):
    results = []
    for gap in (0, 3):
        run = args.work / f"gap-{gap}"
        run.mkdir(mode=0o700)
        log = run / "model.log"
        with log.open("xb") as output:
            result = subprocess.run([executable, args.au0, args.au3, str(gap), vectors, colocated, str(args.last + 1)],
                                    cwd=run, stdout=output, stderr=subprocess.STDOUT, timeout=240)
        transcript = log.read_bytes().splitlines()
        first_log = args.first_work / f"gaps-{gap}.log"
        prior = next(item for item in first["observations"] if item["gap_cycles"] == gap)
        baseline = first_log.read_bytes().splitlines()[:-1]
        audit.require(audit.digest(first_log) == prior["verilator_log_sha256"] and
                      transcript[:len(baseline)] == baseline, f"second-row replay changed the sealed first row at gap {gap}")
        if result.returncode:
            raise ValueError(transcript[-1].decode())
        audit.require(len(transcript) == len(baseline) + 2 * len(expected) + 1, "incomplete second-row model transcript")
        reads = 0
        for index, source in enumerate(expected):
            offset = len(baseline) + 2 * index
            label, *values = transcript[offset].split()
            end, *state = transcript[offset + 1].split()
            au, handle, pixels, slots, updates, fetches, _, _, *stalls, cycles = map(int, values)
            audit.require((label, end) == (b"FIRST_ROW_MB", b"FIRST_ROW_END") and (au, handle, pixels, slots, updates) ==
                          (PICTURE, 0x2115, 384, source["residual_slots"], source["mvd_context_updates"]) and
                          cycles > 0 and len(stalls) == 4 and (gap or not any(stalls)) and
                          list(map(int, state))[:5] == [source["address"] + 1, *source["terminate"]],
                          f"live native second-row observation differs at MB{source['address']}")
            reads += fetches
        tag, count, cycles = transcript[-1].split()
        audit.require(tag == b"TWO_ROW_TOTAL" and int(count) == args.last + 1, "missing native two-row cycle accounting")
        motion_log = run / "au4-raster-direct.log"
        direct = check_neighbors(motion_log, expected)
        results.append({"gap_cycles": gap, "matched_i420_samples": int(count) * 384,
                        "model_cycles": int(cycles), "second_row_model_cycles": int(cycles) - prior["model_cycles"],
                        "second_row_reference_fetches": reads, "matched_second_row_spatial_direct_candidates": direct,
                        "terminal_checkpoint": list(map(int, transcript[-2].split()[1:])),
                        "verilator_log_sha256": audit.digest(log), "raster_candidate_log_sha256": audit.digest(motion_log)})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "oracle", "fixture", "headers", "first_work", "au0", "au3"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--last", type=int, choices=range(242, LAST + 1), default=LAST)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    first = json.loads(PRIOR.read_text())
    report = json.loads(SOURCE.read_text())
    detail = args.oracle / DETAIL
    original = json.loads(probe.SOURCE.read_text())
    refs = {str(au): audit.digest(path) for au, path in ((0, args.au0), (3, args.au3))}
    audit.require(audit.digest(args.first_work / PRIOR.name) == audit.digest(PRIOR) and first["native_span"] == [0, 239] and
                  audit.digest(args.oracle / REPORT) == audit.digest(SOURCE) and
                  audit.digest(detail) == report["original_source_trace_details_sha256"] and
                  audit.digest(args.fixture / "packet_manifest.json") == original["packet_manifest_sha256"] and
                  refs == first["reference_rasters_sha256"], "expected sealed first-row RTL, original second row and reference surfaces")
    args.work.mkdir(mode=0o700, parents=True)
    records = json.loads(detail.read_text())
    vectors, colocated, expected = fixture(args, first, report, records, original["pictures"][0])
    executable, compiled = build(args, first)
    observations = replay(args, executable, vectors, colocated, expected, first)
    transitions = []
    for address in (240, 241, 242):
        info = expected[address - COLUMNS]
        transitions.append({**info, "original_au3_colocated": records[str(address)].get("COLOCATED", [])})
    receipt = {"schema": "hawkeye-sony-au4-native-second-row-v1", "source_au": 4,
               "native_span": [0, args.last], "reference_rasters_sha256": refs, "same_native_cabac_instance": True,
               "prior_first_row_rtl_sha256": audit.digest(PRIOR), "source_oracle_sha256": audit.digest(SOURCE),
               "source_vectors_sha256": audit.digest(vectors), "colocated_inputs_sha256": audit.digest(colocated),
               "compiled_sources_sha256": compiled, "first_second_row_transitions": transitions,
               "second_row_motion_modes": dict(Counter("skip" if row["skip"] else "direct" if row["direct"] else row["geometry"]
                                                        for row in expected)), "observations": observations,
               "integration_sources_sha256": {path.name: audit.digest(path) for path in
                                              (Path(__file__), HERE / "stage_au4_second_row.py", MONITOR)}}
    output = args.work / "sony-b-au4-second-row-rtl.json"
    output.write_text(json.dumps(receipt, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
