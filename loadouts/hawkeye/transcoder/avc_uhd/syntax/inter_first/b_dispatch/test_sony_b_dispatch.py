#!/usr/bin/env python3
"""Drive two original row-aligned B VCL slices through one decoder instance."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from probe_b_picture import COLUMNS, END_2, NATIVE_AU, ORACLE_LOG, RTL_1, SOURCE_FULL, SOURCE_PICTURE, START_2, first_rtl, picture_headers, stock_slice_two
from stage_b_dispatch import HERE, MOTION, STATE, TOP, stage_driver, stage_entropy, stage_motion, stage_state, stage_top


BASE, RECT = first_rtl.BASE, first_rtl.RECT
SOURCE = HERE / SOURCE_PICTURE
COUNTERS = first_rtl.COUNTERS


def second_vectors(args, rows, manifest, identity, stock):
    levels, pixels = RECT.split.prior.samples(args.oracle_work / ORACLE_LOG)
    _, _, matrices, offsets = BASE.trace_sources(args.headers)
    native = BASE.row.original_nal(args.fixture, manifest, {"au": NATIVE_AU, "first_mb": START_2})
    span = (rows[-1]["cabac"]["terminate"][0] + 7) // 8
    offset = identity["cabac_rbsp_byte_offset"]
    cabac = native[offset:offset + span]
    initial = int.from_bytes(cabac[:2], "big") >> 7
    BASE.require(sha256(native).hexdigest() == identity["rbsp_sha256"] and len(cabac) == span and
                 initial == identity["initial_cabac_offset"], "original later VCL CABAC bytes changed")
    path = args.work / "private-b-second-vcl-vectors.txt"
    retired = []
    with path.open("x") as out:
        for relative, row in enumerate(rows):
            address = relative + START_2
            BASE.require(row["mb_address"] == address and row["source_slice"] == 2, "second VCL coordinates changed")
            local = {**row, "mb_address": relative, "mb_y": relative // COLUMNS}
            geometry, motion, edges = first_rtl.raster.parse_motion(local, retired)
            retired.append(edges)
            direct, skipped = row["direct"], row["skipped"]
            grid, horizontal, vertical = geometry == "8x8", geometry == "16x8", geometry == "8x16"
            mb_type = 0 if direct else {"16x16": 2, "16x8": 6, "8x16": 7, "8x8": 22}[geometry]
            direction = 4 if direct else 5 if grid else 2
            type_commits = 1 if skipped else 2 if direct else 7 if grid or horizontal or vertical else 4
            cbp, transform = row["cbp"], row["transform_8x8"]
            BASE.require((transform or not (cbp & 15)) and (not grid or row["subtypes"] == [[i, 1, 0, 0, 1] for i in range(4)]),
                         f"MB {address} exceeds the audited L1 geometry or transform path")
            steps, commits = row["cabac"], row["mvd_context_updates"]
            neighbors = [rows[index] for index in (relative - 1 if row["mb_x"] else -1, relative - COLUMNS) if index >= 0]
            BASE.require(steps["skip"][4] == 24 + sum(not neighbor["skipped"] for neighbor in neighbors),
                         f"MB {address} did not use the slice-local skip context")
            left = rows[relative - 1]["cbp"] >> 4 if row["mb_x"] else 0
            top = rows[relative - COLUMNS]["cbp"] >> 4 if relative >= COLUMNS else 0
            cbp_context = 81 + (left == 2) + 2 * (top == 2) if cbp >> 4 else 77 + (left != 0) + 2 * (top != 0)
            transform_neighbors = sum(neighbor["transform_8x8"] for neighbor in neighbors)
            predicted = [pixels[relative]["PRED", plane] for plane in range(3)]
            reconstructed = [pixels[relative]["RECON", plane] for plane in range(3)]
            BASE.require([sha256(plane).hexdigest() for plane in predicted] == row["prediction_plane_sha256"] and
                         [sha256(plane).hexdigest() for plane in reconstructed] == row["reconstruction_plane_sha256"] and
                         tuple(reconstructed) == stock[relative] and (cbp != 0 or predicted == reconstructed),
                         f"MB {address} differs from the original source pixels")
            if skipped:
                BASE.require(set(steps) == {"skip", "terminate"} and cbp == transform == row["qp_delta"] == row["nonzero_levels"] == 0,
                             f"MB {address} B-skip contained unexpected syntax")
            print(NATIVE_AU, identity["raw_slice_type"], identity["slice_qp_y"], initial, mb_type, direction,
                  *steps.get("type", steps["skip"])[:3], *steps.get("mvd", steps["skip"])[:3], *motion[0][2:],
                  cabac[:8].hex(), b"".join(predicted).hex(), len(commits), file=out)
            for update in commits:
                print(*update, file=out)
            print(len(cabac) - 8, cbp, transform, row["qp"], row["qp_delta"], *offsets[3], file=out)
            for state in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*steps.get(state, steps.get("cbp", steps["skip"]))[:3], file=out)
            print(cabac[8:].hex(), *(matrices[3][i].hex() for i in (7, 4, 5)), b"".join(reconstructed).hex(), file=out)
            for block in BASE.block_references(levels[relative], RECT.split.POC, cbp):
                print(*block, file=out)
            motion += [(0, 0, 0, 0)] * (4 - len(motion))
            print(address, *motion[0][:2], *steps["skip"], cbp_context, type_commits, 1, 1, 1, 1, 1,
                  int(horizontal), *motion[1], int(vertical), int(grid), transform_neighbors, *motion[2], *motion[3], file=out)
    return path, cabac


def build(args, receipt, rows):
    direct = RECT.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.first_work, args.raster_work, args.grid_work, first_rtl.raster.first.GRID, first_rtl.raster.MOTION_SOURCE.parent,
              direct.NEXT, direct.RECON, BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first", BASE.AVC,
              BASE.AVC / "residual", BASE.row.CABAC, RECT.split.prior.QPEL, RECT.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in receipt["compiled_source_sha256"].items():
        matching = [folder / name for folder in lookup if (folder / name).is_file() and BASE.digest(folder / name) == expected]
        BASE.require(matching, f"seal does not match the first-slice source {name}")
        sources[name] = matching[0]
    work = args.work
    staged = [stage_entropy(sources.pop("pb_b_raster_replay_top.sv"), work),
              stage_top(sources.pop("sony_b_raster_tb.sv"), work),
              stage_driver(sources.pop("sony_b_raster_tb.cpp"), work, START_2, rows[-1]["mb_address"],
                           bool(rows[-1]["cabac"]["terminate"][3])),
              stage_motion(sources.pop("avc_cabac_b_l1_raster_motion.sv"), work),
              stage_state(sources.pop("avc_uhd_p_raster_syntax_state.sv"), work)]
    staged.extend(source for source in sources.values() if source.suffix != ".svh")
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", work / "obj", "--top-module", TOP, f"-I{BASE.row.CABAC}", lint, *staged],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    staged.extend(source for source in sources.values() if source.suffix == ".svh")
    return work / "obj" / f"V{TOP}", {path.name: BASE.digest(path) for path in staged}


def replay(args, executable, vectors, rows, previous):
    prior_vectors = args.first_work / "private-b-raster-vectors.txt"
    observations = []
    for gap, control in zip((0, 3), previous["observations"], strict=True):
        log = args.work / f"gaps-{gap}.log"
        with log.open("x") as output:
            subprocess.run([executable, args.reference, prior_vectors, vectors, str(gap)], stdout=output,
                           stderr=subprocess.STDOUT, check=True, timeout=720)
        lines = log.read_bytes().splitlines(keepends=True)
        BASE.require(len(lines) == START_2 + len(rows) and sha256(b"".join(lines[:START_2])).hexdigest() ==
                     control["verilator_log_sha256"], "running the second slice changed the exact first-slice replay")
        added = Counter()
        for relative, line in enumerate(lines[START_2:]):
            au, x, pixels, mvd, fetches, clamps, tail, *stalls = map(int, line.split())
            BASE.require((au, x, pixels, mvd) == (NATIVE_AU, START_2 + relative, 384, len(rows[relative]["mvd_context_updates"])) and
                         (not rows[relative]["skipped"] or tail == 0) and (all(stalls) if gap else not any(stalls)),
                         f"incomplete original second-slice prediction or reconstruction at MB {x}")
            added.update(dict(zip(COUNTERS, (pixels, pixels, fetches, clamps, mvd, tail), strict=True)))
        observations.append({"gap_cycles": gap, "first_vcl": control["total"], "second_vcl": dict(added),
                             "macroblocks": len(lines), "first_vcl_log_sha256": control["verilator_log_sha256"],
                             "two_vcl_log_sha256": BASE.digest(log)})
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work", "grid_work", "raster_work", "first_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--second-blocks", type=int, default=END_2 - START_2)
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    picture = json.loads(SOURCE.read_text())
    sealed = json.loads(RECT.split.DIRECT.toprow.SEALED.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    inventory_path = args.oracle_work / SOURCE_FULL
    BASE.require(COLUMNS + 1 <= args.second_blocks <= END_2 - START_2 and
                 BASE.digest(args.prefix) == picture["native_prefix_sha256"] and
                 BASE.digest(manifest_path) == picture["packet_manifest_sha256"] == sealed["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == sealed["native_reference_i420_sha256"] and
                 BASE.digest(inventory_path) == picture["second_slice_inventory_sha256"], "expected the original Sony B second slice")
    manifest = json.loads(manifest_path.read_text())
    identity = picture_headers(args.headers, args.fixture, manifest)[1]
    expected_slice = picture["slices"][1]
    BASE.require(not expected_slice["first_unsupported"] and all(expected_slice[key] == value for key, value in identity.items()),
                 "second-slice header identity or source coverage changed")
    rows = json.loads(inventory_path.read_text())["macroblocks"][:args.second_blocks]
    stock = stock_slice_two(args.ffmpeg, args.prefix, manifest)
    vectors, cabac = second_vectors(args, rows, manifest, identity, stock)
    previous = json.loads(RTL_1.read_text())
    executable, compiled = build(args, previous, rows)
    observations = replay(args, executable, vectors, rows, previous)
    output = args.work / "sony-b-dispatch.json"
    output.write_text(json.dumps({"native_au": NATIVE_AU, "physical_hardware": False, "checkpoint_seeded": False,
                                  "global_reset_between_vcl": False, "native_vcl_starts_per_schedule": 2,
                                  "previous_first_vcl_sha256": BASE.digest(RTL_1), "source_audit_sha256": BASE.digest(SOURCE),
                                  "second_vcl_initial": identity, "second_vcl_first_skip": rows[0]["cabac"]["skip"],
                                  "second_vcl_first_motion": rows[0]["coded_motion"],
                                  "second_vcl_first_top_edge_available_mb": START_2 + COLUMNS,
                                  "second_vcl_cabac_window_bytes": len(cabac), "second_vcl_cabac_window_sha256": sha256(cabac).hexdigest(),
                                  "second_vcl_last_terminate": rows[-1]["cabac"]["terminate"], "compiled_sources_sha256": compiled,
                                  "observations": observations}, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
