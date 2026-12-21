#!/usr/bin/env python3
"""Replay original Sony B AU 1 through two uninterrupted raster rows."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from probe_b_raster import COLUMNS, FIRST_ROW, ORACLE_LOG, WORK_INVENTORY, stock_pixels
from stage_b_raster import HERE, TOP, stage_driver, stage_entropy, stage_motion, stage_tail, stage_top
import test_sony_b_first_row as first


BASE, RECT = first.BASE, first.RECT
SOURCE = HERE / "sony-b-raster-source.json"
MOTION_SOURCE = HERE.parent / "raster/avc_cabac_p_raster_motion.sv"
SYNTAX_STATE = HERE.parent / "raster/avc_uhd_p_raster_syntax_state.sv"
ORIGINS = {"16x16": ((0, 0),), "16x8": ((0, 0), (0, 2)),
           "8x16": ((0, 0), (2, 0)), "8x8": ((0, 0), (2, 0), (0, 2), (2, 2))}


def scan(x, y):
    return 8 * (y // 2) + 4 * (x // 2) + 2 * (y % 2) + x % 2


def predict(neighbors, preference=None):
    if preference is not None and neighbors[preference] is not None:
        return neighbors[preference][0]
    available = [part for part in neighbors if part is not None]
    if len(available) == 1:
        return available[0][0]
    vectors = [part[0] if part else (0, 0) for part in neighbors]
    return tuple(sorted(values)[1] for values in zip(*vectors, strict=True))


def parse_motion(row, retired):
    address, column, raster_y = row["mb_address"], row["mb_x"], row["mb_y"]
    geometry, = [shape for shape in ORIGINS if row[f"partition_{shape}"]]
    direct, skipped = row["direct"], row["skipped"]
    origin = ORIGINS[geometry]
    width = 2 if geometry in ("8x16", "8x8") else 4
    height = 2 if geometry in ("16x8", "8x8") else 4
    grid = {item["subblock"]: item for item in row["motion_grid"]}
    BASE.require(len(grid) == 16 and set(grid) == set(range(16)) and not row["intra"] and row["spatial_direct"] == 1 and
                 row["direct_8x8_inference"] == row["l1_count"] == 1 and row["weighted_bipred_idc"] == 0 and
                 all(item["list"] == 1 and item["ref_idx"] == 0 and item["ffmpeg_ref_poc"] == 65536 for item in grid.values()),
                 f"MB {address} is outside the original single L1 reference raster path")
    internal = {}

    def neighbor(x, y):
        if y < 0:
            if not raster_y:
                return None
            index = address - COLUMNS
            if x < 0:
                return retired[index - 1][scan(3, 3)] if column else None
            if x == 4:
                return retired[index + 1][scan(0, 3)] if column < COLUMNS - 1 else None
            return retired[index][scan(x, 3)]
        if x < 0:
            return retired[address - 1][scan(3, y)] if column else None
        return internal.get(scan(x, y)) if x < 4 else None

    coded = row["coded_motion"]
    BASE.require(len(coded) == (0 if direct else len(origin)) and (not skipped or direct) and
                 (not direct or (geometry == "16x16" and not row["mvd_context_updates"])),
                 f"MB {address} has an unsupported direct or coded motion partition")
    parts = []
    for part, (x, y) in enumerate(origin):
        a, b, c, d = neighbor(x - 1, y), neighbor(x, y - 1), neighbor(x + width, y - 1), neighbor(x - 1, y - 1)
        diagonal = c if c is not None else d
        prefer = (1, 0)[part] if geometry == "16x8" else (0, 2)[part] if geometry == "8x16" else None
        mv_pred = predict((a, b, diagonal), prefer)
        delta = (0, 0)
        if direct and "direct_neighbors" in row:
            native = [item for item in row["direct_neighbors"] if item["list"] == 1]
            reliable = {0: a, 1: b, 2: c} if c else {0: a, 1: b, 2: c, 3: d}
            for index, candidate in reliable.items():
                observed = native[index]
                BASE.require(observed["reference"] == (0 if candidate else -2) and
                             tuple(observed["mv_qpel"]) == (candidate[0] if candidate else (0, 0)),
                             f"MB {address} Direct neighbor {'ABCD'[index]} differs from committed motion")
        if not direct:
            item = coded[part]
            delta = item["mvd_x_qpel"], item["mvd_y_qpel"]
            abs_sum = tuple(sum(nbr[1][axis] for nbr in (a, b) if nbr) for axis in range(2))
            BASE.require(item["subblock"] == scan(x, y) and item["list"] == 1 and
                         (item["predict_x_qpel"], item["predict_y_qpel"]) == mv_pred and
                         (item["neighbor_abs_x"], item["neighbor_abs_y"]) == abs_sum,
                         f"MB {address} partition {part} predictors or MVD contexts differ")
        mv = tuple(a + b for a, b in zip(mv_pred, delta, strict=True))
        for by in range(y, y + height):
            for bx in range(x, x + width):
                index = scan(bx, by)
                cell = grid[index]
                BASE.require(mv == (cell["mv_x_qpel"], cell["mv_y_qpel"]),
                             f"MB {address} partition {part} differs from stock motion")
                internal[index] = (mv, RECT.magnitudes(delta))
        parts.append(delta + mv)
    return geometry, parts, internal


def vectors(args, original, rows, manifest, previous):
    levels, pixels = RECT.split.prior.samples(args.oracle_work / ORACLE_LOG)
    headers, qp_base, matrices, offsets = BASE.trace_sources(args.headers)
    header = headers[RECT.split.AU]
    pps, poc, raw_type = (header[key] for key in ("pic_parameter_set_id", "pic_order_cnt_lsb", "slice_type"))
    qp = qp_base[pps] + header["slice_qp_delta"]
    BASE.require((poc, raw_type, qp) == (RECT.split.POC, 6, 23) and header["cabac_init_idc"] == 0 and
                 header["direct_spatial_mv_pred_flag"] == header["disable_deblocking_filter_idc"] == 1,
                 "expected the original progressive first Sony B slice")
    cabac = RECT.split.prior.syntax_window(args.fixture, manifest, original, rows)
    BASE.require(sha256(cabac[:previous["cabac_window_bytes"]]).hexdigest() == previous["cabac_window_sha256"],
                 "extended original bytes differ from the sealed first row")
    source = args.work / "private-b-raster-vectors.txt"
    retired = []
    with source.open("x") as stream:
        for address, row in enumerate(rows):
            BASE.require(row["mb_address"] == address and row["source_slice"] == rows[0]["source_slice"],
                         f"MB {address} is outside the original raster slice")
            geometry, motion, edge = parse_motion(row, retired)
            retired.append(edge)
            direct, skipped, grid = bool(row["direct"]), bool(row["skipped"]), geometry == "8x8"
            horizontal, vertical = geometry == "16x8", geometry == "8x16"
            mb_type = 0 if direct else {"16x16": 2, "16x8": 6, "8x16": 7, "8x8": 22}[geometry]
            direction = 4 if direct else 5 if grid else 2
            type_commits = 1 if skipped else 2 if direct else 7 if grid or horizontal or vertical else 4
            cbp, transform = row["cbp"], row["transform_8x8"]
            BASE.require(transform or not (cbp & 15), f"MB {address} needs unverified luma 4x4 residual")
            steps, commits = row["cabac"], row["mvd_context_updates"]
            if skipped:
                BASE.require(set(steps) == {"skip", "terminate"} and cbp == transform == row["qp_delta"] == row["nonzero_levels"] == 0,
                             f"MB {address} emitted residual syntax during B-skip")
            near = [rows[index] for index in (address - 1 if row["mb_x"] else -1, address - COLUMNS) if index >= 0]
            skip_context = 24 + sum(not neighbor["skipped"] for neighbor in near)
            BASE.require(steps["skip"][4] == skip_context, f"MB {address} did not use the causal skip context")
            chroma = cbp >> 4
            left = rows[address - 1]["cbp"] >> 4 if row["mb_x"] else 0
            top = rows[address - COLUMNS]["cbp"] >> 4 if row["mb_y"] else 0
            cbp_context = 81 + (left == 2) + 2 * (top == 2) if chroma else 77 + (left != 0) + 2 * (top != 0)
            transform_neighbors = sum(neighbor["transform_8x8"] for neighbor in near)
            pred = [pixels[address]["PRED", plane] for plane in range(3)]
            recon = [pixels[address]["RECON", plane] for plane in range(3)]
            BASE.require([sha256(plane).hexdigest() for plane in pred] == row["prediction_plane_sha256"] and
                         [sha256(plane).hexdigest() for plane in recon] == row["reconstruction_plane_sha256"] and
                         (cbp != 0 or pred == recon), f"MB {address} differs from oracle pixels")
            print(RECT.split.AU, raw_type, qp, int.from_bytes(cabac[:2], "big") >> 7, mb_type, direction,
                  *steps.get("type", steps["skip"])[:3], *steps.get("mvd", steps["skip"])[:3], *motion[0][2:],
                  cabac[:8].hex(), b"".join(pred).hex(), len(commits), file=stream)
            for update in commits:
                print(*update, file=stream)
            print(len(cabac) - 8, cbp, transform, row["qp"], row["qp_delta"], *offsets[pps], file=stream)
            for state in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*steps.get(state, steps.get("cbp", steps["skip"]))[:3], file=stream)
            print(cabac[8:].hex(), *(matrices[pps][i].hex() for i in (7, 4, 5)), b"".join(recon).hex(), file=stream)
            for block in BASE.block_references(levels[address], poc, cbp):
                print(*block, file=stream)
            motion += [(0, 0, 0, 0)] * (4 - len(motion))
            print(address, *motion[0][:2], *steps["skip"], cbp_context, type_commits, 1, 1, 1, 1, 1,
                  int(horizontal), *motion[1], int(vertical), int(grid), transform_neighbors, *motion[2], *motion[3], file=stream)
    return source, cabac


def build(args, receipt):
    direct = RECT.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.first_row_work, args.grid_work, first.GRID, direct.NEXT, direct.RECON, BASE.MVD, BASE.MOTION, BASE.SYNTAX,
              BASE.SYNTAX / "native_first", BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC, RECT.split.prior.QPEL,
              RECT.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in receipt["compiled_sources_sha256"].items():
        matching = [folder / name for folder in lookup if (folder / name).is_file() and BASE.digest(folder / name) == expected]
        BASE.require(matching, f"seal does not match the first-row source {name}")
        sources[name] = matching[0]
    work = args.work
    staged = [stage_entropy(sources.pop("pb_b_first_row_replay_top.sv"), work),
              stage_top(sources.pop("sony_b_first_row_tb.sv"), work),
              stage_driver(sources.pop("sony_b_first_row_tb.cpp"), work, args.blocks - 1),
              stage_tail(sources.pop("avc_cabac_b_first_row_tail.sv"), work),
              stage_motion(MOTION_SOURCE, work), SYNTAX_STATE]
    for name in ("avc_uhd_b_spatial_direct_l1.sv", "avc_uhd_toprow_inter_state.sv", "avc_cabac_b_l1_grid_motion.sv"):
        sources.pop(name)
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


def replay(args, executable, cases, rows, previous):
    observations = []
    names = ("prediction_samples", "reconstruction_samples", "reference_fetches", "clamped_fetches", "mvd_context_commits",
             "tail_context_commits")
    for gap, control in zip((0, 3), previous["observations"], strict=True):
        result = subprocess.run([executable, args.reference, cases, str(gap)], text=True, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=240)
        log = args.work / f"gaps-{gap}.log"
        log.write_text(result.stdout)
        result.check_returncode()
        prefix, added = Counter(), Counter()
        for address, line in enumerate(result.stdout.splitlines()):
            au, x, pixels, mvd, fetches, clamps, tail, *stalls = map(int, line.split())
            BASE.require(au == RECT.split.AU and x == address and pixels == 384 and mvd == len(rows[address]["mvd_context_updates"]) and
                         (not rows[address]["skipped"] or tail == 0) and (all(stalls) if gap else not any(stalls)),
                         f"incomplete causal raster prediction or reconstruction at MB {address}")
            buckets = prefix if address < COLUMNS else added
            buckets.update(dict(zip(names, (pixels, pixels, fetches, clamps, mvd, tail), strict=True)))
        BASE.require(int((prefix["prediction_samples"] + added["prediction_samples"]) / 384) == args.blocks and
                     all(prefix[key] == control[key] for key in names), "raster replay differs from sealed first row or stopped early")
        observations.append({"gap_cycles": gap, "first_row": dict(prefix), "added_macroblocks": args.blocks - COLUMNS,
                             "added_row": dict(added), "verilator_log_sha256": BASE.digest(log)})
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work", "grid_work", "first_row_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--blocks", type=int, default=480)
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    inventory_path = args.oracle_work / WORK_INVENTORY
    inventory = json.loads(inventory_path.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    source = json.loads(SOURCE.read_text())
    original = json.loads(RECT.split.prior.DIRECT_PROOF.read_text())
    original_reference = json.loads(RECT.split.DIRECT.toprow.SEALED.read_text())
    BASE.require(241 <= args.blocks <= 480 and BASE.digest(inventory_path) == source["source_inventory_sha256"] and
                 BASE.digest(args.prefix) == inventory["native_prefix_sha256"] and
                 BASE.digest(manifest_path) == inventory["packet_manifest_sha256"] == original_reference["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == original_reference["native_reference_i420_sha256"], "expected the original Sony B raster")
    rows = inventory["macroblocks"][:args.blocks]
    stock = stock_pixels(args.ffmpeg, args.prefix, manifest)
    for address, row in enumerate(rows):
        BASE.require([sha256(plane).hexdigest() for plane in stock[address]] == row["reconstruction_plane_sha256"],
                     f"stock FFmpeg does not match the source inventory at MB {address}")
    previous = json.loads(FIRST_ROW.read_text())
    cases, cabac = vectors(args, original, rows, manifest, previous)
    executable, compiled = build(args, previous)
    observations = replay(args, executable, cases, rows, previous)
    output = args.work / "sony-b-raster.json"
    output.write_text(json.dumps({"native_au": RECT.split.AU, "macroblocks": args.blocks, "physical_hardware": False,
                                  "checkpoint_seeded": False, "single_slice_start_per_schedule": True,
                                  "original_cabac_window_bytes": len(cabac), "original_cabac_window_sha256": sha256(cabac).hexdigest(),
                                  "last_terminate": rows[-1]["cabac"]["terminate"], "prior_first_row_sha256": BASE.digest(FIRST_ROW),
                                  "source_inventory_sha256": BASE.digest(SOURCE), "compiled_source_sha256": compiled,
                                  "observations": observations}, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
