#!/usr/bin/env python3
"""Replay the original B row through both rectangular partition orientations."""

import argparse
from collections import defaultdict
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess

from stage_b_rect import TOP, stage_driver, stage_entropy, stage_top
import test_sony_b_split as split


HERE = Path(__file__).resolve().parent
BASE = split.BASE
PRIOR_SPLIT = HERE.parent / "b_split/sony-b-split.json"
PRIOR_ROW = HERE.parent / "b_row/sony-b-first-row-replay.json"
INVENTORY = HERE.parent / "b_row/sony-b-first-row-inventory.json"


def complete_contexts(args, oracle):
    # FFmpeg's default log mode folds adjacent identical commits once a
    # probability state saturates. Keep every commit in the differential.
    source = args.oracle_work / "src"
    for name, expected in oracle["augmented_source_sha256"].items():
        BASE.require(BASE.digest(source / "libavcodec" / name) == expected, f"the pinned oracle source changed: {name}")
    log = args.work / "source-repeat-contexts.log"
    with log.open("x") as output:
        subprocess.run([source / "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "repeat+info", "-xerror", "-threads", "1",
                        "-f", "h264", "-i", args.prefix, "-map", "0:v:0", "-f", "null", "-"], stdout=output,
                       stderr=subprocess.STDOUT, timeout=90, check=True)
    contexts = defaultdict(list)
    pattern = rf"HAWKEYE_NEXT_MVD_CONTEXT {split.POC} (\d+) (\d+) (\d+) (\d+)"
    for x, index, state, mps in re.findall(pattern, log.read_text()):
        contexts[int(x)].append([int(index), int(state), int(mps)])
    rows, restored = [], {}
    for record in oracle["macroblocks"][:args.blocks]:
        x = record["mb_x"]
        old, full = record["mvd_context_updates"], contexts[x]
        BASE.require(len(full) >= len(old) and [key for key, _ in groupby(full)] == [key for key, _ in groupby(old)],
                     f"MB {x} repeated-message trace differs from the original oracle")
        if full != old:
            restored[x] = len(full) - len(old)
        rows.append({**record, "mvd_context_updates": full})
    return rows, restored


def magnitudes(pair):
    return tuple(min(abs(value), 70) for value in pair)


def primary_motion(record, left, left_abs):
    x = record["mb_x"]
    horizontal, vertical = bool(record["partition_16x8"]), bool(record["partition_8x16"])
    inferred = bool(record["direct"])
    grid = record["motion_grid"]
    BASE.require(sum((record["partition_16x16"], horizontal, vertical)) == 1 and not (record["intra"] or record["skipped"]) and
                 record["spatial_direct"] == record["direct_8x8_inference"] == record["l1_count"] == 1 and
                 record["weighted_bipred_idc"] == 0 and record["transform_8x8"] == 1 and
                 len(grid) == 16 and {sample["subblock"] for sample in grid} == set(range(16)) and
                 all(sample["list"] == 1 and sample["ref_idx"] == 0 and sample["ffmpeg_ref_poc"] == 65536 for sample in grid),
                 f"MB {x} is outside the verified 16x16 or rectangular L1 prediction scope")
    parts = []
    for part in range(2 if horizontal or vertical else 1):
        pairs = {(g["mv_x_qpel"], g["mv_y_qpel"]) for g in grid if
                 ((g["subblock"] // 8 if horizontal else g["subblock"] // 4 % 2 if vertical else 0) == part)}
        BASE.require(len(pairs) == 1, f"MB {x} has different motion inside partition {part}")
        parts.append(pairs.pop())
    commits = record["mvd_context_updates"]
    messages = record["coded_motion"]
    if inferred:
        BASE.require(not (horizontal or vertical or commits or messages) and parts[0] == left[0] and
                     record["cabac"]["mvd"][:3] == record["cabac"]["type"][:3],
                     f"MB {x} did not inherit the retained top edge without coded motion")
        return 0, 4, 2, parts, [(0, 0)]

    BASE.require(len(messages) == len(parts) and commits, f"missing L1 motion syntax for MB {x}")
    deltas = []
    for index, (source, mv) in enumerate(zip(messages, parts, strict=True)):
        delta = source["mvd_x_qpel"], source["mvd_y_qpel"]
        predictor = left[index] if horizontal else parts[0] if vertical and index else left[0]
        if index:
            first_abs = magnitudes(deltas[0])
            neighbors = tuple(a + b for a, b in zip(left_abs[1], first_abs, strict=True)) if horizontal else first_abs
        else:
            neighbors = left_abs[0]
        BASE.require(source["list"] == 1 and source["subblock"] == index * (8 if horizontal else 4) and
                     (source["predict_x_qpel"], source["predict_y_qpel"]) == predictor and
                     (source["neighbor_abs_x"], source["neighbor_abs_y"]) == neighbors and
                     tuple(a + b for a, b in zip(predictor, delta, strict=True)) == mv,
                     f"MB {x} partition {index} differs from the observed neighbor and MVD syntax")
        deltas.append(delta)
    return (6 if horizontal else 7 if vertical else 2), 2, (7 if horizontal or vertical else 4), parts, deltas


def vectors(args, manifest, oracle, stock, previous):
    levels, pixels = split.prior.samples(args.oracle_work / "b-next-probe.log")
    headers, qp_base, matrices, chroma_offsets = BASE.trace_sources(args.headers)
    header = headers[split.AU]
    pps, poc, raw_type = (header[key] for key in ("pic_parameter_set_id", "pic_order_cnt_lsb", "slice_type"))
    qp = qp_base[pps] + header["slice_qp_delta"]
    BASE.require((poc, raw_type, qp) == (split.POC, 6, 23) and header["cabac_init_idc"] == 0 and
                 header["direct_spatial_mv_pred_flag"] == header["disable_deblocking_filter_idc"] == 1,
                 "expected the original progressive first Sony B slice")
    direct_proof = json.loads(split.prior.DIRECT_PROOF.read_text())
    cabac = split.prior.syntax_window(args.fixture, manifest, direct_proof, oracle)
    length = previous["cabac_window_bytes"]
    BASE.require(sha256(cabac[:length]).hexdigest() == previous["cabac_window_sha256"],
                 "extended data differ from the sealed 17-macroblock CABAC prefix")
    path = args.work / "private-b-rect-vectors.txt"
    observations = []
    left = left_abs = [(0, 0), (0, 0)]
    left_chroma = 0
    with path.open("x") as stream:
        for x, record in enumerate(oracle):
            BASE.require(x == record["mb_x"], "source macroblocks are out of order")
            mb_type, direction, type_commits, mvs, deltas = primary_motion(record, left, left_abs)
            horizontal, vertical = bool(record["partition_16x8"]), bool(record["partition_8x16"])
            edge_indices = (0, 1) if horizontal else (1, 1) if vertical else (0, 0)
            left = [mvs[index] for index in edge_indices]
            left_abs = [magnitudes(deltas[index]) for index in edge_indices]
            steps = record["cabac"]
            commits = record["mvd_context_updates"]
            pred = [pixels[x]["PRED", plane] for plane in range(3)]
            recon = [pixels[x]["RECON", plane] for plane in range(3)]
            BASE.require([sha256(p).hexdigest() for p in pred] == record["prediction_plane_sha256"] and
                         [sha256(p).hexdigest() for p in recon] == record["reconstruction_plane_sha256"] and
                         tuple(recon) == stock[x], f"MB {x} differs from the stock pixel oracle")
            cbp = steps["cbp"][3]
            chroma = cbp >> 4
            cbp_context = 81 + int(left_chroma == 2) if chroma else 77 + int(left_chroma != 0)
            left_chroma = chroma
            print(split.AU, raw_type, qp, int.from_bytes(cabac[:2], "big") >> 7, mb_type, direction,
                  *steps["type"][:3], *steps["mvd"][:3], *mvs[0], cabac[:8].hex(), b"".join(pred).hex(), len(commits),
                  file=stream)
            for commit in commits:
                print(*commit, file=stream)
            print(len(cabac) - 8, cbp, steps["tx"][3], *steps["qp"][3:], *chroma_offsets[pps], file=stream)
            for phase in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*steps[phase][:3], file=stream)
            print(cabac[8:].hex(), *(matrices[pps][i].hex() for i in (7, 4, 5)), b"".join(recon).hex(), file=stream)
            for block in BASE.block_references(levels[x], poc, cbp):
                print(*block, file=stream)
            second_delta, second_mv = (deltas[1], mvs[1]) if horizontal or vertical else ((0, 0), (0, 0))
            print(x, *deltas[0], *steps["skip"], cbp_context, type_commits, 1, 1, 1, 1, 1,
                  int(horizontal), *second_delta, *second_mv, int(vertical), file=stream)
            observations.append({"mb_x": x, "partition": "16x8" if horizontal else "8x16" if vertical else "16x16",
                                 "direct": bool(record["direct"]), "mvd_qpel": deltas, "mv_qpel": mvs,
                                 "right_edge_mv_qpel": left, "mvd_context_commits": len(commits), "terminate": steps["terminate"]})
    return path, cabac, observations


def build(work, previous_work, verilator, receipt, last_x):
    prior = split.prior
    direct = prior.direct
    direct.toprow.stage_tail(direct.RECON / "avc_cabac_inter_transform8_tail.sv", work)
    lookup = [work, previous_work, direct.NEXT, direct.RECON, BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first",
              BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC, prior.QPEL, prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in receipt["compiled_sources_sha256"].items():
        matching = [folder / name for folder in lookup if (folder / name).is_file() and BASE.digest(folder / name) == expected]
        BASE.require(matching, f"seal does not match the prior B split source {name}")
        sources[name] = matching[0]
    staged = [stage_entropy(sources.pop("pb_b_split_replay_top.sv"), work),
              stage_top(sources.pop("sony_b_split_tb.sv"), work),
              stage_driver(sources.pop("sony_b_split_tb.cpp"), work, last_x)]
    staged.extend(source for source in sources.values() if source.suffix != ".svh")
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", work / "obj", "--top-module", TOP, f"-I{BASE.row.CABAC}", lint, *staged],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    staged.extend(source for source in sources.values() if source.suffix == ".svh")
    return work / "obj" / f"V{TOP}", {p.name: BASE.digest(p) for p in staged}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work", "split_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--blocks", type=int, default=30)
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    inventory = json.loads(INVENTORY.read_text())
    source = args.oracle_work / "sony-b-next-inventory.json"
    oracle = json.loads(source.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    original = json.loads(split.DIRECT.toprow.SEALED.read_text())
    BASE.require(18 <= args.blocks <= 30 and BASE.digest(source) == inventory["source_inventory_sha256"] and
                 BASE.digest(args.prefix) == oracle["native_prefix_sha256"] and
                 BASE.digest(manifest_path) == oracle["packet_manifest_sha256"] == original["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == original["native_reference_i420_sha256"], "expected the sealed original Sony B row")
    previous = json.loads(PRIOR_ROW.read_text())
    stock = split.prior.decode_stock(args.ffmpeg, args.prefix, manifest, args.blocks)
    rows, restored = complete_contexts(args, oracle)
    cases, cabac, expected = vectors(args, manifest, rows, stock, previous)
    executable, compiled = build(args.work, args.split_work, Path(shutil.which(args.verilator) or args.verilator).resolve(),
                                 json.loads(PRIOR_SPLIT.read_text()), args.blocks - 1)
    evidence = []
    for gap in (0, 3):
        run = subprocess.run([executable, args.reference, cases, str(gap)], text=True, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=180)
        (args.work / f"gaps-{gap}.log").write_text(run.stdout)
        run.check_returncode()
        schedule = []
        for line in run.stdout.splitlines():
            au, x, pixels, mvd_commits, fetches, clamps, tail_commits, *stalls = map(int, line.split())
            BASE.require(au == split.AU and x == len(schedule) and pixels == 384 and
                         mvd_commits == expected[x]["mvd_context_commits"] and
                         (all(stalls) if gap else not any(stalls)), f"incomplete original B prediction or reconstruction at MB {x}")
            schedule.append({"mb_x": x, "prediction_samples": pixels, "reconstruction_samples": pixels,
                             "reference_fetches": fetches, "clamped_fetches": clamps, "mvd_context_commits": mvd_commits,
                             "tail_context_commits": tail_commits, "stalls": stalls})
        BASE.require(len(schedule) == args.blocks, "the live B row stopped before the verified endpoint")
        evidence.append({"gap_cycles": gap, "macroblocks": schedule})
    output = args.work / "sony-b-rect.json"
    output.write_text(json.dumps({"scope": "original Sony B row through both L1 rectangular partition orientations", "native_au": split.AU,
                                  "physical_hardware": False, "single_slice_start_per_schedule": True, "checkpoint_seeded": False,
                                  "earlier_row_receipt_sha256": BASE.digest(PRIOR_ROW), "cabac_window_bytes": len(cabac),
                                  "row_inventory_sha256": BASE.digest(INVENTORY), "cabac_window_sha256": sha256(cabac).hexdigest(),
                                  "restored_repeated_mvd_contexts": restored,
                                  "compiled_sources_sha256": compiled, "source_macroblocks": expected, "observations": evidence},
                                 indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
