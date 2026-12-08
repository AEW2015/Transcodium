#!/usr/bin/env python3
"""Replay the five remaining original Sony B VCLs in bounded RTL simulation."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from probe_b_later_vcls import COLUMNS, FINAL_START, HERE, INDEX, LATER, PICTURE, SPAN_SOURCE, THIRD_PROOF, stock_later
import test_sony_b_full_third as third
from stage_b_later_vcls import stage_driver


BASE = third.BASE


def build(args, sealed):
    prior = third.prior
    direct = third.RECT.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.third_work, args.luma4_work, args.span_work, args.intra_work, args.dispatch_work, args.raster_work,
              args.grid_work, third.P_STAGE, prior.INTER / "intra_chroma", direct.RECON, direct.NEXT, BASE.MVD, BASE.MOTION,
              BASE.SYNTAX, BASE.SYNTAX / "native_first", BASE.SYNTAX / "intra8_two_edges", BASE.AVC, BASE.AVC / "residual",
              BASE.row.CABAC, third.RECT.split.prior.QPEL, third.RECT.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in sealed["compiled_sources_sha256"].items():
        if name.endswith(".inc"):
            continue
        matches = [folder / name for folder in lookup if (folder / name).is_file() and BASE.digest(folder / name) == expected]
        BASE.require(matches, f"sealed third B VCL source differs: {name}")
        sources[name] = matches[0]
    driver = stage_driver(sources.pop(f"{third.TOP}.cpp"), args.work)
    lint = args.work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (args.work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1", "--Mdir", args.work / "obj",
                        "--top-module", third.TOP, f"-I{BASE.row.CABAC}", lint, driver,
                        *(path for path in sources.values() if path.suffix != ".svh")], env=env(verilator), stdout=output,
                       stderr=subprocess.STDOUT, check=True, timeout=240)
    return args.work / "obj" / f"V{third.TOP}", {path.name: BASE.digest(path) for path in [*sources.values(), driver, lint]}


def original_payload(args, manifest, header, source):
    start = header["first_mb"]
    rbsp = BASE.row.original_nal(args.fixture, manifest, {"au": PICTURE.NATIVE_AU, "first_mb": start})
    payload = rbsp[header["cabac_rbsp_byte_offset"]:]
    BASE.require(sha256(rbsp).hexdigest() == header["rbsp_sha256"] and
                 sha256(payload).hexdigest() == header["cabac_rbsp_payload_sha256"] == source["cabac_rbsp_payload_sha256"] and
                 len(payload) == (source["native_terminate"][0] + 7) // 8 == source["cabac_payload_bytes"] and
                 int.from_bytes(payload[:2], "big") >> 7 == header["initial_cabac_offset"] == source["initial_cabac_offset"],
                 f"original B VCL CABAC payload changed at MB {start}")
    return payload


def vectors(path, header, rows, stock, source_log, payload, matrices, offsets):
    prior = third.prior
    levels, pixels = third.RECT.split.prior.samples(source_log)
    retired = []
    with path.open("x") as output:
        for index, row in enumerate(rows):
            address = header["first_mb"] + index
            end_bin = int(address == header["last_mb"])
            BASE.require(row["mb_address"] == address and row["cabac"]["terminate"][3] == end_bin and
                         tuple(pixels[index]["RECON", plane] for plane in range(3)) == stock[index],
                         f"source address, slice continuity, or stock reconstruction changed at MB {address}")
            # The sealed solver's retirement indices are relative to the third slice start.
            geometry, motion, edges = prior.motion_record({**row, "mb_address": third.START + index}, retired)
            retired.append(edges)
            direct, skipped = bool(row["direct"]), bool(row["skipped"])
            horizontal, vertical, grid = geometry == "16x8", geometry == "8x16", geometry == "8x8"
            mb_type = 0 if direct else {"16x16": 2, "16x8": 6, "8x16": 7, "8x8": 22}[geometry]
            direction = 4 if direct else 5 if grid else 2
            type_commits = 1 if skipped else 2 if direct else 7 if grid or horizontal or vertical else 4
            cbp, transform = row["cbp"], row["transform_8x8"]
            steps, commits = row["cabac"], row["mvd_context_updates"]
            left = rows[index - 1] if row["mb_x"] else None
            top = rows[index - COLUMNS] if index >= COLUMNS else None
            near = [item for item in (left, top) if item]
            BASE.require(steps["skip"][4] == 24 + sum(not neighbor["skipped"] for neighbor in near),
                         f"source skip context crossed the native slice boundary at MB {address}")
            lc, tc = (neighbor["cbp"] >> 4 if neighbor else 0 for neighbor in (left, top))
            cbp_context = 81 + (lc == 2) + 2 * (tc == 2) if cbp >> 4 else 77 + (lc != 0) + 2 * (tc != 0)
            prediction = [pixels[index]["PRED", plane] for plane in range(3)]
            BASE.require([sha256(plane).hexdigest() for plane in prediction] == row["prediction_plane_sha256"] and
                         (cbp or tuple(prediction) == stock[index]), f"original prediction reference changed at MB {address}")
            print(PICTURE.NATIVE_AU, header["raw_slice_type"], header["slice_qp_y"], header["initial_cabac_offset"],
                  mb_type, direction, *steps.get("type", steps["skip"])[:3], *steps.get("mvd", steps["skip"])[:3],
                  *motion[0][2:], payload[:8].hex(), b"".join(prediction).hex(), len(commits), file=output)
            for update in commits:
                print(*update, file=output)
            print(len(payload) - 8 if index == 0 else 0, cbp, transform, row["qp"], row["qp_delta"], *offsets, file=output)
            for state in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*steps.get(state, steps.get("cbp", steps["skip"]))[:3], file=output)
            if index == 0:
                print(payload[8:].hex(), file=output)
            print(*(matrix.hex() for matrix in matrices), b"".join(stock[index]).hex(), file=output)
            block_refs = prior.luma4_references if not transform and (cbp & 15) else BASE.block_references
            for block in block_refs(levels[index], third.RECT.split.POC, cbp):
                print(*block, file=output)
            motion += [(0, 0, 0, 0)] * (4 - len(motion))
            print(address, *motion[0][:2], *steps["skip"], cbp_context, type_commits, 1, 1, 1, 1, 1,
                  int(horizontal), *motion[1], int(vertical), int(grid), sum(item["transform_8x8"] for item in near),
                  *motion[2], *motion[3], file=output)


def replay(args, executable, work, stimulus, rows, source, header, flags, payload):
    start, last = header["first_mb"], header["last_mb"]
    observations = []
    for gap in (0, 3):
        log = work / f"gaps-{gap}.log"
        with log.open("x") as output:
            subprocess.run([executable, args.reference, str(gap), str(start), str(last), stimulus], stdout=output,
                           stderr=subprocess.STDOUT, check=True, timeout=720)
        stats, tested = Counter(), []
        address, started, ended = start, None, None
        for line in log.read_bytes().splitlines():
            fields = line.split()
            if fields[0] == b"VCL_START":
                BASE.require(started is None and address == start, "duplicate or late native B VCL start")
                started = list(map(int, fields[1:]))
                BASE.require(started == [start, 0, start // COLUMNS, 0, 0, 9, 510, header["initial_cabac_offset"]],
                             f"original B VCL did not start with fresh arithmetic and neighbor state at MB {start}")
            elif fields[0] == b"VCL_END":
                BASE.require(ended is None and address == last, "duplicate or misplaced native B VCL terminator")
                ended = list(map(int, fields[1:]))
                BASE.require(ended == [last, *source["native_terminate"], len(payload)], "original B VCL end state or byte drain differs")
            elif fields[0] == b"INTER4":
                mb, blocks, left, top = map(int, fields[1:])
                BASE.require(address == mb and blocks == 26 and (left, top) == flags[mb],
                             f"native luma4 residual count or causal coded flags changed at MB {address}")
                tested.append({"address": mb, "residual_slots": blocks, "left_cbf": left, "top_cbf": top})
            else:
                au, mb, pixels, mvd, fetches, clamps, tail, *stalls = map(int, fields)
                row = rows[address - start]
                BASE.require(started and (au, mb, pixels, mvd) == (PICTURE.NATIVE_AU, address, 384, len(row["mvd_context_updates"])) and
                             (not row["skipped"] or tail == 0) and len(stalls) == 4 and (all(stalls) if gap else not any(stalls)),
                             f"native B inter comparison differs at MB {address}")
                stats.update(dict(zip(third.prior.COUNTERS, (pixels, pixels, fetches, clamps, mvd, tail), strict=True)))
                address += 1
        BASE.require(address == last + 1 and started and ended and [item["address"] for item in tested] == source["inter4_addresses"],
                     f"original B VCL at MB {start} has incomplete macroblock or inter4 coverage")
        observations.append({"gap_cycles": gap, "macroblocks": len(rows), "inter": dict(stats),
                             "total_reconstruction_samples": len(rows) * 384, "native_start": started,
                             "native_terminate_and_bytes": ended, "inter4_macroblocks": tested, "verilator_log_sha256": BASE.digest(log)})
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work", "third_work", "grid_work", "raster_work",
                 "dispatch_work", "intra_work", "span_work", "luma4_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--slice", type=int, choices=range(4, 9), action="append", dest="slices")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    oracle_path = args.oracle_work / INDEX
    oracle = json.loads(oracle_path.read_text())
    plan = json.loads(LATER.read_text())["slices"]
    sealed = json.loads(THIRD_PROOF.read_text())
    source = json.loads(SPAN_SOURCE.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    reference = json.loads(third.RECT.split.DIRECT.toprow.SEALED.read_text())
    BASE.require(BASE.digest(oracle_path) == BASE.digest(HERE / INDEX) and BASE.digest(LATER) == oracle["later_plan_sha256"] and
                 BASE.digest(THIRD_PROOF) == oracle["prior_third_rtl_sha256"] and BASE.digest(args.prefix) == source["native_prefix_sha256"] and
                 BASE.digest(manifest_path) == reference["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == reference["native_reference_i420_sha256"], "expected sealed original B replay inputs")
    headers = PICTURE.picture_headers(args.headers, args.fixture, manifest)
    stock = stock_later(args.ffmpeg, args.prefix, manifest, plan)
    _, _, matrices, offsets = BASE.trace_sources(args.headers)
    weights = sorted((pos, value) for matrix, _, pos, value in BASE.expected_from_trace(args.headers)[3][2] if matrix == 3)
    BASE.require([pos for pos, _ in weights] == list(range(16)), "missing original B inter luma4 scaling matrix")
    matrices = (matrices[3][7], bytes(value for _, value in weights), matrices[3][4], matrices[3][5])
    executable, compiled = build(args, sealed)
    for audit, original in zip(oracle["slices"], plan, strict=True):
        ordinal = audit["slice_number"]
        if args.slices is not None and ordinal not in args.slices:
            continue
        header = headers[ordinal - 1]
        start, last = audit["first_mb"], audit["last_mb"]
        BASE.require((ordinal, start, last, len(audit["inter4_addresses"])) ==
                     (original["slice_number"], header["first_mb"], header["last_mb"], original["inter4_macroblocks"]),
                     "original B VCL span or transform4 census differs")
        inventory = args.oracle_work / f"sony-b-vcl-{ordinal}-full.json"
        BASE.require(BASE.digest(inventory) == audit["source_inventory_sha256"], "canonical detailed B oracle changed")
        rows = json.loads(inventory.read_text())
        payload = original_payload(args, manifest, header, original)
        work = args.work / f"vcl-{ordinal}"
        work.mkdir(mode=0o700)
        stimulus = work / "private-vectors.txt"
        source_log = args.oracle_work / f"b-vcl-{ordinal}.log"
        vectors(stimulus, header, rows, stock[start - FINAL_START:last - FINAL_START + 1], source_log, payload, matrices, offsets[3])
        flags = third.edge_flags(rows, source_log, set(audit["inter4_addresses"]))
        observations = replay(args, executable, work, stimulus, rows, audit, header, flags, payload)
        output = args.work / f"sony-b-vcl-{ordinal}.json"
        output.write_text(json.dumps({"native_au": PICTURE.NATIVE_AU, "slice_number": ordinal, "first_mb": start, "last_mb": last,
                                      "physical_hardware": False, "checkpoint_seeded": False, "single_slice_start_per_schedule": True,
                                      "native_vcl_header": header, "native_terminate": audit["native_terminate"],
                                      "cabac_payload_bytes": len(payload), "cabac_payload_sha256": sha256(payload).hexdigest(),
                                      "later_source_index_sha256": BASE.digest(oracle_path), "source_inventory_sha256": BASE.digest(inventory),
                                      "sealed_third_rtl_sha256": BASE.digest(THIRD_PROOF), "compiled_sources_sha256": compiled,
                                      "vectors_sha256": BASE.digest(stimulus), "observations": observations}, indent=2) + "\n")
        print(output, flush=True)


if __name__ == "__main__":
    main()
