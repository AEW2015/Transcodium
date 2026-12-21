#!/usr/bin/env python3
"""Replay both native AU4 VCLs with two CABAC starts in one RTL instance."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from probe_au4_restart import COLUMNS, DETAIL, FIRST, HERE, LAST, REPORT, START, STOCK, audit, probe, require_memory_headroom
import test_au4_vcl as first
from stage_au4_restart import driver, raster


SOURCE = HERE / REPORT
PRIOR = FIRST / first.RESULT
RESULT = "sony-b-au4-vcl-restart-rtl.json"


def fixture(args, prior, records, source):
    manifest = json.loads((args.fixture / "packet_manifest.json").read_text())
    rbsp = first.BASE.row.original_nal(args.fixture, manifest, {"au": first.PICTURE, "first_mb": START})
    payload = rbsp[source["cabac_rbsp_byte_offset"]:]
    audit.require(len(payload) == source["cabac_payload_bytes"] and sha256(payload).hexdigest() == source["cabac_payload_sha256"],
                  "original second VCL payload changed")
    _, _, weights, offsets = first.BASE.trace_sources(args.headers)
    entries = sorted((pos, val) for index, _, pos, val in first.BASE.expected_from_trace(args.headers)[2][2] if index == 3)
    matrices = (weights[2][7], bytes(value for _, value in entries), weights[2][4], weights[2][5])
    vectors, colocated = (args.work / name for name in ("private-au4-vcl1-vcl2-vectors.txt", "private-au3-colocated-vcl1-vcl2.txt"))
    for start, target, key in ((first.VECTOR, vectors, "source_vectors_sha256"), (first.COLOCATED, colocated, "colocated_inputs_sha256")):
        path = args.first_work / start
        audit.require(audit.digest(path) == prior[key], f"sealed VCL0 input changed at {path.name}")
        shutil.copyfile(path, target)
    expected = []
    with vectors.open("a") as output, colocated.open("a") as colocated_output:
        for address in range(START, LAST + 1):
            item = records[str(address)]
            mb, = item["NEXT_MB"]
            skipped, direct = map(bool, mb[:2])
            _, horizontal, vertical, grid = map(bool, mb[3:7])
            audit.require(not grid and not (direct and (horizontal or vertical)), f"unsupported original topology at MB{address}")
            first.colocated_vector(colocated_output, address, direct, item)
            try:
                if direct:
                    motion, neighbors, fallback = first.original_direct(item)
                    audit.require(all(tuple(cell[4:]) == motion[0][2:] for cell in item["NEXT_GRID"]),
                                  "spatial Direct differs from the original motion grid")
                else:
                    motion = first.motion_records(item, None, False, horizontal, vertical)
                    neighbors, fallback = None, False
            except ValueError as error:
                raise ValueError(f"original AU4 MB{address}: {error}") from error
            kind = 0 if direct else 4 if horizontal else 5 if vertical else 1
            direction = 4 if direct else 1
            type_contexts = 1 if skipped else 2 if direct else 7 if horizontal or vertical else 4
            cbp, tx, qp, delta = mb[7:11]
            steps = {phase: value for phase, *value in item["CABAC"]}
            left = records[str(address - 1)]["NEXT_MB"][0] if address % COLUMNS else None
            above = records[str(address - COLUMNS)]["NEXT_MB"][0] if address >= START + COLUMNS else None
            l_chroma, t_chroma = (edge[7] >> 4 if edge else 0 for edge in (left, above))
            last_ctx = 81 + (l_chroma == 2) + 2 * (t_chroma == 2) if cbp >> 4 else 77 + (l_chroma != 0) + 2 * (t_chroma != 0)
            audit.require(steps["skip"][4] == 24 + sum(not edge[0] for edge in (left, above) if edge) and
                          steps["terminate"][3] == (address == LAST), f"original B-skip or terminate differs at MB{address}")
            pred, recon = ("".join(value for _, value in sorted(item[name])) for name in ("PRED", "RECON"))
            updates = item.get("MVD_CONTEXT", [])
            print(first.PICTURE, 6, source["slice_qp_y"], source["initial_cabac_offset"], kind, direction,
                  *steps.get("type", steps["skip"])[:3], *steps.get("mvd", steps["skip"])[:3], *motion[0][2:],
                  payload[:8].hex(), pred, len(updates), file=output)
            for update in updates:
                print(*update, file=output)
            print(len(payload) - 8 if address == START else 0, cbp, tx, qp, delta, *offsets[2], file=output)
            for phase in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*steps.get(phase, steps.get("cbp", steps["skip"]))[:3], file=output)
            if address == START:
                print(payload[8:].hex(), file=output)
            print(*(matrix.hex() for matrix in matrices), recon, file=output)
            levels = {(first.PICTURE - 3, category, block, position): level
                      for category, block, position, level in item.get("LEVEL", [])}
            residual = first.BASE.block_references(levels, first.PICTURE - 3, cbp)
            for block in residual:
                print(*block, file=output)
            second = motion[1] if len(motion) == 2 else (0, 0, 0, 0)
            print(address, *motion[0][:2], *steps["skip"], last_ctx, type_contexts, 1, 1, 1, 1, 0, int(horizontal),
                  *second, int(vertical), 0, sum(edge[8] for edge in (left, above) if edge), *([0] * 8), file=output)
            expected.append({"address": address, "direct": direct, "neighbors": neighbors, "diagonal_fallback": fallback,
                             "mvd_context_updates": len(updates), "residual_slots": len(residual), "terminate": steps["terminate"]})
    return vectors, colocated, expected


def build(args, prior):
    directories = [args.first_work, *sorted(path for path in args.first_work.parent.iterdir() if path.is_dir())]
    sources = {}
    for name, expected in prior["compiled_sources_sha256"].items():
        inputs = [*(path / name for path in directories), *sorted(first.BASE.AVC.rglob(name))]
        source = next((path for path in inputs if path.is_file() and audit.digest(path) == expected), None)
        audit.require(source is not None, f"missing sealed first VCL compile source {name}")
        sources[name] = source.resolve()
    for name, operation in (("sony_b_intra_tb.cpp", driver), (first.RASTER.name, raster)):
        local = args.work / name
        local.write_text(operation(sources[name].read_text()))
        sources[name] = local
    for name in ("b_intra_case.inc", "b_intra_predict.inc"):
        local = args.work / name
        shutil.copyfile(sources[name], local)
        sources[name] = local
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    env = runpy.run_path(str(first.BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    require_memory_headroom()
    with (args.work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", args.work / "obj", "--top-module", first.THIRD.TOP, f"-I{first.BASE.row.CABAC}", sources["lint.vlt"],
                        *(path for path in sources.values() if path.suffix in (".sv", ".cpp"))],
                       stdout=output, stderr=subprocess.STDOUT, env=env(verilator), check=True, timeout=240)
    return args.work / "obj" / f"V{first.THIRD.TOP}", {name: audit.digest(path) for name, path in sources.items()}


def interleave_strips(top, lower):
    first_rows, second_rows = START // COLUMNS * 16, (LAST - START + 1) // COLUMNS * 16
    y_top, y_lower = first_rows * 3840, second_rows * 3840
    cb_top, cb_lower = y_top // 4, y_lower // 4
    return (top[:y_top] + lower[:y_lower] + top[y_top:y_top + cb_top] + lower[y_lower:y_lower + cb_lower] +
            top[y_top + cb_top:] + lower[y_lower + cb_lower:])


def replay(args, executable, vectors, colocated, expected, prior, report, original, gap):
    run = args.work / f"gap-{gap}"
    run.mkdir(mode=0o700)
    log, capture = run / "model.log", run / "decoded-au4-first-two-vcls.i420"
    with log.open("xb") as output:
        process = subprocess.run([executable, args.au0, args.au3, str(gap), vectors, colocated, str(LAST + 1), capture],
                                 cwd=run, stdout=output, stderr=subprocess.STDOUT, timeout=1500)
    transcript = log.read_bytes().splitlines()
    prior_run = args.first_work / run.name
    prior_observation = next(item for item in prior["observations"] if item["gap_cycles"] == gap)
    prior_log = prior_run / log.name
    baseline = prior_log.read_bytes().splitlines()[:-1]
    audit.require(audit.digest(prior_log) == prior_observation["verilator_log_sha256"] and
                  transcript[:len(baseline)] == baseline, f"native restart changed the sealed VCL0 transcript at gap {gap}")
    if process.returncode:
        raise ValueError(transcript[-1].decode())
    audit.require(len(transcript) == len(baseline) + 2 * len(expected) + 2, "incomplete native VCL restart transcript")
    start_marker, *start = transcript[len(baseline)].split()
    restart = list(map(int, start))
    audit.require(start_marker == b"VCL_START" and restart == [START, 0, 0, 9, 510, original["initial_cabac_offset"]],
                  "native second VCL did not reset coordinates, contexts and arithmetic state")
    terminal, reads = None, 0
    stalled = [0] * 4
    for index, source in enumerate(expected):
        offset = len(baseline) + 1 + 2 * index
        address = source["address"]
        final = address == LAST
        label, *values = transcript[offset + final].split()
        end, *state = transcript[offset + (not final)].split()
        checkpoint = list(map(int, state))
        au, handle, pixels, slots, updates, fetches, _, _, *stalls, cycles = map(int, values)
        audit.require(label == b"FIRST_ROW_MB" and (au, handle, pixels, slots, updates) ==
                      (first.PICTURE, 0x2115, 384, source["residual_slots"], source["mvd_context_updates"]) and
                      cycles > 0 and len(stalls) == 4 and (gap or not any(stalls)), f"native VCL1 checkpoint differs at MB{address}")
        if final:
            audit.require(end == b"VCL_END" and checkpoint == [*report["native_positive_terminate"], original["cabac_payload_bytes"]],
                          "native second VCL did not drain its original positive termination")
            terminal = checkpoint
        else:
            audit.require(end == b"FIRST_ROW_END" and checkpoint[:5] == [address + 1, *source["terminate"]],
                          f"native CABAC arithmetic state differs at MB{address}")
        reads += fetches
        stalled = [total + value for total, value in zip(stalled, stalls, strict=True)]
    tag, count, cycles = transcript[-1].split()
    cycles = int(cycles)
    audit.require(tag == b"VCL_TOTAL" and int(count) == LAST + 1 and terminal is not None and (not gap or all(stalled)),
                  "native restart did not complete with the requested stall coverage")
    motion_log = run / "au4-raster-direct.log"
    prior_motion_log = prior_run / motion_log.name
    prior_motion = prior_motion_log.read_bytes().splitlines(keepends=True)
    motion = motion_log.read_bytes().splitlines(keepends=True)
    audit.require(audit.digest(prior_motion_log) == prior_observation["raster_candidate_log_sha256"] and
                  motion[:len(prior_motion)] == prior_motion, f"sealed VCL0 spatial Direct candidates changed at gap {gap}")
    extension = run / "restart-raster-direct.log"
    extension.write_bytes(b"".join(motion[len(prior_motion):]))
    checked = first.check_neighbors(extension, expected[COLUMNS:])
    first_capture = prior_run / "decoded-vcl1.i420"
    audit.require(audit.digest(first_capture) == prior["stock_i420_sha256"], "sealed VCL0 output no longer matches stock")
    stock = interleave_strips(first_capture.read_bytes(), (args.oracle / STOCK).read_bytes())
    audit.require(capture.read_bytes() == stock, f"native joined I420 strip differs from the original stock at gap {gap}")
    return {"gap_cycles": gap, "combined_i420_samples": len(stock), "second_vcl_i420_samples": (LAST - START + 1) * 384,
            "model_cycles": cycles, "cycles_after_first_vcl": cycles - prior_observation["model_cycles"],
            "second_vcl_reference_fetches": reads, "second_vcl_raster_direct_candidates": checked,
            "second_vcl_above_left_fallbacks": sum(item["diagonal_fallback"] for item in expected[COLUMNS:]),
            "second_vcl_handshake_stall_cycles": dict(zip(("header", "residual", "terminate", "pixels"), stalled, strict=True)),
            "native_restart_checkpoint": restart, "native_positive_terminate": terminal, "combined_i420_sha256": audit.digest(capture),
            "verilator_log_sha256": audit.digest(log), "raster_candidate_log_sha256": audit.digest(motion_log)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "oracle", "fixture", "headers", "first_work", "au0", "au3"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--gaps", type=int, choices=(0, 3), nargs="+", default=(0, 3))
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    audit.require(len(args.gaps) == len(set(args.gaps)), "each gap schedule may be replayed only once per work directory")
    prior, report, original = (json.loads(path.read_text()) for path in (PRIOR, SOURCE, probe.SOURCE))
    refs = {str(au): audit.digest(path) for au, path in ((0, args.au0), (3, args.au3))}
    detail = args.oracle / DETAIL
    audit.require(audit.digest(args.first_work / PRIOR.name) == audit.digest(PRIOR) and prior["native_span"] == [0, START - 1] and
                  audit.digest(args.oracle / REPORT) == audit.digest(SOURCE) and report["native_span"] == [START, LAST] and
                  audit.digest(detail) == report["original_source_trace_details_sha256"] and
                  audit.digest(args.oracle / STOCK) == report["stock_i420_sha256"] and
                  audit.digest(args.fixture / "packet_manifest.json") == original["packet_manifest_sha256"] and
                  refs == prior["reference_rasters_sha256"], "expected sealed AU4 source, VCL0 proof and reference surfaces")
    source = original["pictures"][0]["slices"][1]
    args.work.mkdir(mode=0o700, parents=True)
    vectors, colocated, expected = fixture(args, prior, json.loads(detail.read_text()), source)
    print(f"verified stock motion and checkpoints through original MB{LAST}", flush=True)
    executable, compiled = build(args, prior)
    receipt = {"schema": "hawkeye-sony-au4-native-vcl-restart-v1", "source_au": first.PICTURE, "native_span": [0, LAST],
               "vcl_boundaries": [[0, START - 1], [START, LAST]], "same_native_cabac_instance": True,
               "combined_planar_width": 3840, "combined_planar_height": (LAST + 1) // COLUMNS * 16,
               "source_packet_manifest_sha256": original["packet_manifest_sha256"], "reference_rasters_sha256": refs,
               "prior_vcl0_rtl_sha256": audit.digest(PRIOR), "vcl1_source_oracle_sha256": audit.digest(SOURCE),
               "vcl1_payload_sha256": source["cabac_payload_sha256"], "vcl1_stock_i420_sha256": report["stock_i420_sha256"],
               "source_vectors_sha256": audit.digest(vectors), "colocated_inputs_sha256": audit.digest(colocated),
               "compiled_sources_sha256": compiled, "vcl1_mode_counts": report["native_mode_counts"], "observations": [],
               "integration_sources_sha256": {path.name: audit.digest(path) for path in (Path(__file__), HERE / "stage_au4_restart.py")}}
    output = args.work / RESULT
    for gap in args.gaps:
        observation = replay(args, executable, vectors, colocated, expected, prior, report, source, gap)
        receipt["observations"].append(observation)
        output.write_text(json.dumps(receipt, indent=2) + "\n")
        print(f"native VCL0→VCL1 gap {gap} passed in {observation['model_cycles']:,} cycles. {output}", flush=True)


if __name__ == "__main__":
    main()
