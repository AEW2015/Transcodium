#!/usr/bin/env python3
"""Check native AU4 VCL0 through positive termination in the same decoder."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from probe_au4_vcl import DETAIL, HERE, LAST, REPORT, SECOND, STOCK, audit, probe
from test_au4_second_row import BASE, COLUMNS, PICTURE, THIRD, check_neighbors, colocated_vector, motion_records, original_direct
from stage_au4_vcl import driver

SOURCE = HERE / REPORT
PRIOR = SECOND / "sony-b-au4-second-row-rtl.json"
RASTER = HERE / "au4_vcl_raster.inc"
ROWS_PROVED = 2 * COLUMNS
VECTOR = "private-au4-vcl1-vectors.txt"
COLOCATED = "private-au3-colocated-vcl1.txt"
RESULT = "sony-b-au4-vcl1-rtl.json"


def fixture(args, prior, report, records, source):
    manifest = json.loads((args.fixture / "packet_manifest.json").read_text())
    rbsp = BASE.row.original_nal(args.fixture, manifest, {"au": PICTURE, "first_mb": 0})
    payload = rbsp[source["cabac_rbsp_byte_offset"]:]
    audit.require(len(payload) == report["native_cabac_payload_bytes"] and sha256(payload).hexdigest() ==
                  source["cabac_payload_sha256"], "original first VCL bytes changed")
    _, _, weights, offsets = BASE.trace_sources(args.headers)
    entries = sorted((pos, val) for index, _, pos, val in BASE.expected_from_trace(args.headers)[2][2] if index == 3)
    matrices = (weights[2][7], bytes(value for _, value in entries), weights[2][4], weights[2][5])
    starts = (args.two_work / "private-au4-two-rows-vectors.txt", args.two_work / "private-au3-colocated-two-rows.txt")
    vectors, colocated = args.work / VECTOR, args.work / COLOCATED
    for start, target, key in zip(starts, (vectors, colocated), ("source_vectors_sha256", "colocated_inputs_sha256"), strict=True):
        audit.require(audit.digest(start) == prior[key], f"sealed two-row input changed at {start.name}")
        shutil.copyfile(start, target)
    expected = []
    with vectors.open("a") as output, colocated.open("a") as colocated_output:
        for address in range(ROWS_PROVED, LAST + 1):
            item = records[str(address)]
            mb, = item["NEXT_MB"]
            skipped, direct = map(bool, mb[:2])
            _, horizontal, vertical, grid = map(bool, mb[3:7])
            audit.require(not grid and not (direct and (horizontal or vertical)), f"unsupported original topology at MB{address}")
            colocated_vector(colocated_output, address, direct, item)
            try:
                if direct:
                    motion, neighbors, fallback = original_direct(item)
                    audit.require(all(tuple(cell[4:]) == motion[0][2:] for cell in item["NEXT_GRID"]),
                                  "inferred raster Direct differs from stock motion grid")
                else:
                    motion = motion_records(item, None, False, horizontal, vertical)
                    neighbors, fallback = None, False
            except ValueError as error:
                raise ValueError(f"original AU4 MB{address}: {error}") from error
            steps = {phase: value for phase, *value in item["CABAC"]}
            kind = 0 if direct else 4 if horizontal else 5 if vertical else 1
            direction = 4 if direct else 1
            type_contexts = 1 if skipped else 2 if direct else 7 if horizontal or vertical else 4
            cbp, tx, qp, delta = mb[7:11]
            above = records[str(address - COLUMNS)]["NEXT_MB"][0]
            adjacent = [above] if address % COLUMNS == 0 else [records[str(address - 1)]["NEXT_MB"][0], above]
            l_chroma, t_chroma = (0, above[7] >> 4) if len(adjacent) == 1 else (adjacent[0][7] >> 4, above[7] >> 4)
            last_ctx = 81 + (l_chroma == 2) + 2 * (t_chroma == 2) if cbp >> 4 else 77 + (l_chroma != 0) + 2 * (t_chroma != 0)
            audit.require(steps["skip"][4] == 24 + sum(not edge[0] for edge in adjacent) and
                          steps["terminate"][3] == (address == LAST), f"original B-skip or terminate differs at MB{address}")
            pred, recon = ("".join(value for _, value in sorted(item[name])) for name in ("PRED", "RECON"))
            updates = item.get("MVD_CONTEXT", [])
            print(PICTURE, 6, source["slice_qp_y"], source["initial_cabac_offset"], kind, direction,
                  *steps.get("type", steps["skip"])[:3], *steps.get("mvd", steps["skip"])[:3], *motion[0][2:],
                  payload[:8].hex(), pred, len(updates), file=output)
            for update in updates:
                print(*update, file=output)
            print(0, cbp, tx, qp, delta, *offsets[2], file=output)
            for phase in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*steps.get(phase, steps.get("cbp", steps["skip"]))[:3], file=output)
            print(*(matrix.hex() for matrix in matrices), recon, file=output)
            levels = {(PICTURE - 3, category, block, position): level
                      for category, block, position, level in item.get("LEVEL", [])}
            residual = BASE.block_references(levels, PICTURE - 3, cbp)
            for block in residual:
                print(*block, file=output)
            second = motion[1] if len(motion) == 2 else (0, 0, 0, 0)
            print(address, *motion[0][:2], *steps["skip"], last_ctx, type_contexts, 1, 1, 1, 1, 0, int(horizontal),
                  *second, int(vertical), 0, sum(edge[8] for edge in adjacent), *([0] * 8), file=output)
            expected.append({"address": address, "direct": direct, "neighbors": neighbors, "diagonal_fallback": fallback,
                             "mvd_context_updates": len(updates), "residual_slots": len(residual), "terminate": steps["terminate"]})
    return vectors, colocated, expected


def build(args, prior):
    directories = [args.two_work, *sorted(path for path in args.two_work.parent.iterdir() if path.is_dir())]
    sources = {}
    for name, expected in prior["compiled_sources_sha256"].items():
        inputs = [*(path / name for path in directories), *sorted(BASE.AVC.rglob(name))]
        source = next((path for path in inputs if path.is_file() and audit.digest(path) == expected), None)
        audit.require(source is not None, f"missing sealed second-row compile source {name}")
        sources[name] = source.resolve()
    local = args.work / "sony_b_intra_tb.cpp"
    local.write_text(driver(sources[local.name].read_text()))
    sources[local.name] = local
    for name in ("b_intra_case.inc", "b_intra_predict.inc", RASTER.name):
        local = args.work / name
        shutil.copyfile(RASTER if name == RASTER.name else sources[name], local)
        sources[name] = local
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (args.work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", args.work / "obj", "--top-module", THIRD.TOP, f"-I{BASE.row.CABAC}", sources["lint.vlt"],
                        *(path for path in sources.values() if path.suffix in (".sv", ".cpp"))],
                       stdout=output, stderr=subprocess.STDOUT, env=env(verilator), check=True, timeout=240)
    return args.work / "obj" / f"V{THIRD.TOP}", {name: audit.digest(path) for name, path in sources.items()}


def replay(args, executable, vectors, colocated, expected, prior, report):
    observations = []
    stock = (args.oracle / STOCK).read_bytes()
    for gap in args.gaps:
        run = args.work / f"gap-{gap}"
        run.mkdir(mode=0o700)
        log, raster = run / "model.log", run / "decoded-vcl1.i420"
        with log.open("xb") as output:
            result = subprocess.run([executable, args.au0, args.au3, str(gap), vectors, colocated, str(LAST + 1), raster],
                                    cwd=run, stdout=output, stderr=subprocess.STDOUT, timeout=900)
        transcript = log.read_bytes().splitlines()
        prior_run = args.two_work / run.name
        prior_observation = next(item for item in prior["observations"] if item["gap_cycles"] == gap)
        prior_log = prior_run / log.name
        baseline = prior_log.read_bytes().splitlines()[:-1]
        audit.require(audit.digest(prior_log) == prior_observation["verilator_log_sha256"] and
                      transcript[:len(baseline)] == baseline, f"native replay changed the sealed first 480 blocks at gap {gap}")
        if result.returncode:
            raise ValueError(transcript[-1].decode())
        audit.require(len(transcript) == len(baseline) + 2 * len(expected) + 1, "incomplete original VCL model transcript")
        reads = sum(int(line.split()[6]) for line in baseline if line.split()[0] in (b"MB0", b"LIVE_DIRECT", b"FIRST_ROW_MB"))
        stalled = [0] * 4
        termination = None
        for index, source in enumerate(expected):
            offset = len(baseline) + 2 * index
            address = source["address"]
            final = address == LAST
            label, *values = transcript[offset + final].split()
            end, *state = transcript[offset + (not final)].split()
            checkpoint = list(map(int, state))
            au, handle, pixels, slots, updates, fetches, _, _, *stalls, cycles = map(int, values)
            audit.require(label == b"FIRST_ROW_MB" and (au, handle, pixels, slots, updates) ==
                          (PICTURE, 0x2115, 384, source["residual_slots"], source["mvd_context_updates"]) and
                          cycles > 0 and len(stalls) == 4 and (gap or not any(stalls)),
                          f"native VCL sample, MVD context or residual slot differs at MB{address}")
            if final:
                audit.require(end == b"VCL_END" and checkpoint ==
                              [*report["native_positive_terminate"], report["native_cabac_payload_bytes"]],
                              "native decoder did not drain the original positive termination")
                termination = checkpoint
            else:
                audit.require(end == b"FIRST_ROW_END" and checkpoint[:5] == [address + 1, *source["terminate"]],
                              f"native live CABAC checkpoint differs at MB{address}")
            reads += fetches
            stalled = [total + value for total, value in zip(stalled, stalls, strict=True)]
        tag, count, cycles = transcript[-1].split()
        audit.require(tag == b"VCL_TOTAL" and int(count) == LAST + 1 and termination is not None,
                      "missing native VCL termination or cycle accounting")
        motion_log = run / "au4-raster-direct.log"
        prior_motion_log = prior_run / motion_log.name
        prior_motion = prior_motion_log.read_bytes().splitlines(keepends=True)
        motion = motion_log.read_bytes().splitlines(keepends=True)
        audit.require(audit.digest(prior_motion_log) == prior_observation["raster_candidate_log_sha256"] and
                      motion[:len(prior_motion)] == prior_motion, f"sealed raster Direct candidates changed at gap {gap}")
        extension = run / "continued-raster-direct.log"
        extension.write_bytes(b"".join(motion[len(prior_motion):]))
        direct = check_neighbors(extension, expected)
        audit.require(raster.read_bytes() == stock, f"accepted RTL I420 raster differs from original stock at gap {gap}")
        observations.append({"gap_cycles": gap, "matched_i420_samples": len(stock), "model_cycles": int(cycles),
                             "reference_fetches": reads, "matched_raster_direct_candidates": len(prior_motion) + direct,
                             "continued_above_left_fallbacks": sum(item["diagonal_fallback"] for item in expected),
                             "continued_handshake_stall_cycles": dict(zip(("header", "residual", "terminate", "pixels"), stalled, strict=True)),
                             "native_positive_terminate": termination, "reconstructed_i420_sha256": audit.digest(raster),
                             "verilator_log_sha256": audit.digest(log), "raster_candidate_log_sha256": audit.digest(motion_log)})
        print(f"native AU4 VCL0 gap {gap} passed in {int(cycles):,} cycles", flush=True)
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "oracle", "fixture", "headers", "two_work", "au0", "au3"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--gaps", type=int, choices=(0, 3), nargs="+", default=(0, 3))
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    audit.require(len(args.gaps) == len(set(args.gaps)), "each gap schedule may be replayed only once per work directory")
    prior, report, original = (json.loads(path.read_text()) for path in (PRIOR, SOURCE, probe.SOURCE))
    detail = args.oracle / DETAIL
    refs = {str(au): audit.digest(path) for au, path in ((0, args.au0), (3, args.au3))}
    audit.require(audit.digest(args.two_work / PRIOR.name) == audit.digest(PRIOR) and prior["native_span"] == [0, ROWS_PROVED - 1] and
                  audit.digest(args.oracle / REPORT) == audit.digest(SOURCE) and report["native_span"] == [0, LAST] and
                  audit.digest(detail) == report["original_source_trace_details_sha256"] and
                  audit.digest(args.oracle / STOCK) == report["stock_vcl_i420_sha256"] and
                  audit.digest(args.fixture / "packet_manifest.json") == original["packet_manifest_sha256"] and
                  refs == prior["reference_rasters_sha256"], "expected the sealed two-row RTL, original VCL and reference surfaces")
    args.work.mkdir(mode=0o700, parents=True)
    source = original["pictures"][0]["slices"][0]
    vectors, colocated, expected = fixture(args, prior, report, json.loads(detail.read_text()), source)
    print(f"verified stock motion, CABAC checkpoints and vectors through original MB{LAST}", flush=True)
    executable, compiled = build(args, prior)
    observations = replay(args, executable, vectors, colocated, expected, prior, report)
    receipt = {"schema": "hawkeye-sony-au4-native-first-vcl-v1", "source_au": PICTURE, "vcl_index": 0,
               "native_span": [0, LAST], "same_native_cabac_instance": True, "stock_planar_width": report["stock_planar_width"],
               "stock_planar_height": report["stock_planar_height"], "stock_i420_sha256": report["stock_vcl_i420_sha256"],
               "reference_rasters_sha256": refs, "prior_two_row_rtl_sha256": audit.digest(PRIOR), "source_oracle_sha256": audit.digest(SOURCE),
               "source_packet_manifest_sha256": original["packet_manifest_sha256"], "source_payload_sha256": source["cabac_payload_sha256"],
               "source_vectors_sha256": audit.digest(vectors), "colocated_inputs_sha256": audit.digest(colocated),
               "compiled_sources_sha256": compiled, "native_mode_counts": report["native_mode_counts"], "observations": observations,
               "integration_sources_sha256": {path.name: audit.digest(path) for path in (Path(__file__), HERE / "stage_au4_vcl.py", RASTER)}}
    output = args.work / RESULT
    output.write_text(json.dumps(receipt, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
