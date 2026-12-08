#!/usr/bin/env python3
"""Replay the original first B row through zero residual and B_L1_8x8."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from stage_b_grid import HERE, MOTION, TOP, stage_driver, stage_entropy, stage_predictor, stage_top
import test_sony_b_rect as rect


BASE = rect.BASE
PRIOR = HERE.parent / "b_rect/sony-b-rect.json"


def grid_motion(record, left, left_abs):
    grid = record["motion_grid"]
    BASE.require(record["partition_8x8"] and not (record["intra"] or record["direct"] or record["skipped"]) and
                 record["spatial_direct"] == record["direct_8x8_inference"] == record["l1_count"] == 1 and
                 record["weighted_bipred_idc"] == 0 and len(grid) == 16 and
                 {item["subblock"] for item in grid} == set(range(16)) and
                 all(item["list"] == 1 and item["ref_idx"] == 0 and item["ffmpeg_ref_poc"] == 65536 for item in grid),
                 "expected four original B_L1_8x8 partitions")
    motion, deltas = [], []
    for part in range(4):
        vectors = {(item["mv_x_qpel"], item["mv_y_qpel"]) for item in grid if item["subblock"] // 4 == part}
        BASE.require(len(vectors) == 1, f"different motion within original 8x8 partition {part}")
        motion.append(vectors.pop())
    messages = record["coded_motion"]
    BASE.require(len(messages) == 4 and record["mvd_context_updates"], "missing original B_8x8 motion syntax")
    for part, item in enumerate(messages):
        if part == 0:
            predicted, absolute = left[0], left_abs[0]
        elif part == 1:
            predicted, absolute = motion[0], rect.magnitudes(deltas[0])
        elif part == 2:
            predicted = tuple(sorted(axis)[1] for axis in zip(left[1], motion[0], motion[1], strict=True))
            absolute = tuple(a + b for a, b in zip(left_abs[1], rect.magnitudes(deltas[0]), strict=True))
        else:
            predicted = tuple(sorted(axis)[1] for axis in zip(motion[2], motion[1], motion[0], strict=True))
            absolute = tuple(a + b for a, b in zip(*map(rect.magnitudes, (deltas[1], deltas[2])), strict=True))
        delta = item["mvd_x_qpel"], item["mvd_y_qpel"]
        BASE.require(item["list"] == 1 and item["subblock"] == 4 * part and
                     (item["predict_x_qpel"], item["predict_y_qpel"]) == predicted and
                     (item["neighbor_abs_x"], item["neighbor_abs_y"]) == absolute and
                     tuple(a + b for a, b in zip(predicted, delta, strict=True)) == motion[part],
                     f"B_8x8 partition {part} differs from the original neighboring motion")
        deltas.append(delta)
    return 22, 5, 7, motion, deltas


def vectors(args, manifest, rows, stock, previous):
    split = rect.split
    levels, pixels = split.prior.samples(args.oracle_work / "b-next-probe.log")
    headers, qp_base, matrices, chroma_offsets = BASE.trace_sources(args.headers)
    header = headers[split.AU]
    pps, poc, raw_type = (header[key] for key in ("pic_parameter_set_id", "pic_order_cnt_lsb", "slice_type"))
    qp = qp_base[pps] + header["slice_qp_delta"]
    BASE.require((poc, raw_type, qp) == (split.POC, 6, 23) and header["cabac_init_idc"] == 0 and
                 header["direct_spatial_mv_pred_flag"] == header["disable_deblocking_filter_idc"] == 1,
                 "expected the original progressive first Sony B slice")
    direct_proof = json.loads(split.prior.DIRECT_PROOF.read_text())
    cabac = split.prior.syntax_window(args.fixture, manifest, direct_proof, rows)
    BASE.require(sha256(cabac[:previous["cabac_window_bytes"]]).hexdigest() == previous["cabac_window_sha256"],
                 "extended bytes differ from the sealed 30-macroblock CABAC prefix")
    output = args.work / "private-b-grid-vectors.txt"
    left = left_abs = [(0, 0), (0, 0)]
    left_chroma = left_transform = 0
    evidence = []
    with output.open("x") as stream:
        for x, source in enumerate(rows):
            cbp, transform = source["cbp"], source["transform_8x8"]
            BASE.require(x == source["mb_x"] and (transform == 1 or not (cbp & 15)),
                         f"MB {x} requires an unverified 4x4 luma residual")
            horizontal, vertical, grid = map(bool, (source["partition_16x8"], source["partition_8x16"], source["partition_8x8"]))
            if grid:
                mb_type, direction, type_commits, motion, deltas = grid_motion(source, left, left_abs)
            else:
                # The sealed rectangular helper checks motion independently of the residual.
                mb_type, direction, type_commits, motion, deltas = rect.primary_motion(
                    {**source, "transform_8x8": 1}, left, left_abs)
            edges = (1, 3) if grid else (0, 1) if horizontal else (1, 1) if vertical else (0, 0)
            left = [motion[i] for i in edges]
            left_abs = [rect.magnitudes(deltas[i]) for i in edges]
            steps, commits = source["cabac"], source["mvd_context_updates"]
            chroma = cbp >> 4
            cbp_context = 81 + int(left_chroma == 2) if chroma else 77 + int(left_chroma != 0)
            pred = [pixels[x]["PRED", plane] for plane in range(3)]
            recon = [pixels[x]["RECON", plane] for plane in range(3)]
            BASE.require([sha256(p).hexdigest() for p in pred] == source["prediction_plane_sha256"] and
                         [sha256(p).hexdigest() for p in recon] == source["reconstruction_plane_sha256"] and
                         tuple(recon) == stock[x] and (cbp != 0 or pred == recon), f"MB {x} differs from the stock pixels")
            print(rect.split.AU, raw_type, qp, int.from_bytes(cabac[:2], "big") >> 7, mb_type, direction,
                  *steps["type"][:3], *steps["mvd"][:3], *motion[0], cabac[:8].hex(), b"".join(pred).hex(), len(commits),
                  file=stream)
            for commit in commits:
                print(*commit, file=stream)
            print(len(cabac) - 8, cbp, transform, source["qp"], source["qp_delta"], *chroma_offsets[pps], file=stream)
            for state in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*steps.get(state, steps["cbp"])[:3], file=stream)
            print(cabac[8:].hex(), *(matrices[pps][i].hex() for i in (7, 4, 5)), b"".join(recon).hex(), file=stream)
            for block in BASE.block_references(levels[x], poc, cbp):
                print(*block, file=stream)
            partitions = list(zip(deltas, motion, strict=True)) + [((0, 0), (0, 0))] * (4 - len(motion))
            second, third, fourth = [delta + mv for delta, mv in partitions[1:]]
            print(x, *deltas[0], *steps["skip"], cbp_context, type_commits, 1, 1, 1, 1, 1,
                  int(horizontal), *second, int(vertical), int(grid), left_transform, *third, *fourth, file=stream)
            left_chroma, left_transform = chroma, transform
            evidence.append({"mb_x": x, "partition": "8x8" if grid else "16x8" if horizontal else "8x16" if vertical else "16x16",
                             "direct": bool(source["direct"]), "coded_block_pattern": cbp, "transform_8x8": bool(transform),
                             "mvd_qpel": deltas, "mv_qpel": motion, "right_edge_mv_qpel": left,
                             "mvd_context_commits": len(commits), "terminate": steps["terminate"]})
    return output, cabac, evidence


def build(args, receipt):
    direct = rect.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.rect_work, args.split_work, direct.NEXT, direct.RECON, BASE.MVD, BASE.MOTION, BASE.SYNTAX,
              BASE.SYNTAX / "native_first", BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC,
              rect.split.prior.QPEL, rect.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in receipt["compiled_sources_sha256"].items():
        matching = [folder / name for folder in lookup if (folder / name).is_file() and BASE.digest(folder / name) == expected]
        BASE.require(matching, f"seal does not match the rectangular source {name}")
        sources[name] = matching[0]
    work = args.work
    old_predictor = "avc_uhd_inter_p_row_predict.sv"
    staged = [stage_entropy(sources.pop("pb_b_rect_replay_top.sv"), work),
              stage_top(sources.pop("sony_b_rect_tb.sv"), work),
              stage_driver(sources.pop("sony_b_rect_tb.cpp"), work, args.blocks - 1),
              stage_predictor(sources.pop(old_predictor), work), HERE / f"{MOTION}.sv"]
    sources.pop("avc_cabac_b_l1_row_motion.sv")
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


def seal(full_receipt, output):
    receipt = json.loads(full_receipt.read_text())
    source_rows = receipt.pop("source_macroblocks")
    schedules = receipt.pop("observations")
    checkpoints = {30, 32, 33, len(source_rows) - 1}
    counters = ("prediction_samples", "reconstruction_samples", "reference_fetches", "clamped_fetches",
                "mvd_context_commits", "tail_context_commits")
    receipt.update({"macroblocks": len(source_rows), "full_receipt_sha256": BASE.digest(full_receipt),
                    "source_checkpoints": [row for row in source_rows if row["mb_x"] in checkpoints],
                    "observations": [{"gap_cycles": schedule["gap_cycles"], "macroblocks": len(schedule["macroblocks"]),
                                      **{key: sum(row[key] for row in schedule["macroblocks"]) for key in counters},
                                      "checkpoints": [row for row in schedule["macroblocks"] if row["mb_x"] in checkpoints]}
                                     for schedule in schedules]})
    output.write_text(json.dumps(receipt, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work", "split_work", "rect_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--blocks", type=int, default=33)
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    inventory = json.loads(rect.INVENTORY.read_text())
    inventory_path = args.oracle_work / "sony-b-next-inventory.json"
    oracle = json.loads(inventory_path.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    original = json.loads(rect.split.DIRECT.toprow.SEALED.read_text())
    BASE.require(31 <= args.blocks <= 167 and BASE.digest(inventory_path) == inventory["source_inventory_sha256"] and
                 BASE.digest(args.prefix) == oracle["native_prefix_sha256"] and
                 BASE.digest(manifest_path) == oracle["packet_manifest_sha256"] == original["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == original["native_reference_i420_sha256"], "expected the original Sony B row")
    receipt = json.loads(PRIOR.read_text())
    stock = rect.split.prior.decode_stock(args.ffmpeg, args.prefix, manifest, args.blocks)
    rows, restored = rect.complete_contexts(args, oracle)
    cases, cabac, expected = vectors(args, manifest, rows, stock, receipt)
    executable, compiled = build(args, receipt)
    observations = []
    for gap in (0, 3):
        run = subprocess.run([executable, args.reference, cases, str(gap)], text=True, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=180)
        (args.work / f"gaps-{gap}.log").write_text(run.stdout)
        run.check_returncode()
        schedule = []
        for line in run.stdout.splitlines():
            au, x, pixels, mvd_commits, fetches, clamps, tail_commits, *stalls = map(int, line.split())
            BASE.require(au == rect.split.AU and x == len(schedule) and pixels == 384 and
                         mvd_commits == expected[x]["mvd_context_commits"] and (all(stalls) if gap else not any(stalls)),
                         f"incomplete B prediction or reconstruction at MB {x}")
            schedule.append({"mb_x": x, "prediction_samples": pixels, "reconstruction_samples": pixels,
                             "reference_fetches": fetches, "clamped_fetches": clamps, "mvd_context_commits": mvd_commits,
                             "tail_context_commits": tail_commits, "stalls": stalls})
        BASE.require(len(schedule) == args.blocks, "live B row stopped before the requested endpoint")
        observations.append({"gap_cycles": gap, "macroblocks": schedule})
    full = args.work / "sony-b-grid-full.json"
    full.write_text(json.dumps({"scope": "original Sony B row including zero residual and B_L1_8x8", "native_au": rect.split.AU,
                                  "physical_hardware": False, "single_slice_start_per_schedule": True, "checkpoint_seeded": False,
                                  "earlier_rect_receipt_sha256": BASE.digest(PRIOR), "cabac_window_bytes": len(cabac),
                                  "row_inventory_sha256": BASE.digest(rect.INVENTORY), "cabac_window_sha256": sha256(cabac).hexdigest(),
                                  "restored_repeated_mvd_contexts": restored, "compiled_sources_sha256": compiled,
                                  "source_macroblocks": expected, "observations": observations}, indent=2) + "\n")
    output = args.work / "sony-b-grid.json"
    seal(full, output)
    print(output)


if __name__ == "__main__":
    main()
