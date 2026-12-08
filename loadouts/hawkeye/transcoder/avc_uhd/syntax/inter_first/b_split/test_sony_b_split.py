#!/usr/bin/env python3
"""Replay original Sony B L1 macroblocks through the first 16x8 partition and following Direct."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from stage_b_split import ROW_MOTION, ROW_PROOF, TOP, prior, stage_driver, stage_entropy, stage_motion, stage_predictor, stage_top


HERE = Path(__file__).resolve().parent
BASE = prior.BASE
DIRECT = prior.direct
AU = prior.NATIVE_AU
POC = prior.POC
PRIOR_PROOF = HERE.parent / "b_next/sony-b-l1-run.json"


def motion(record, left):
    x = record["mb_x"]
    split = bool(record["partition_16x8"])
    inferred = bool(record["direct"])
    grid = record["motion_grid"]
    BASE.require((bool(record["partition_16x16"]) ^ split) and not (record["intra"] or record["skipped"]) and
                 record["spatial_direct"] == record["direct_8x8_inference"] == record["l1_count"] == 1 and
                 record["weighted_bipred_idc"] == 0 and record["transform_8x8"] == 1 and
                 {sample["subblock"] for sample in grid} == set(range(16)) and len(grid) == 16 and
                 all(sample["list"] == 1 and sample["ref_idx"] == 0 and sample["ffmpeg_ref_poc"] == 65536 for sample in grid),
                 f"MB {x} is outside the verified unweighted single-L1 partition scope")
    parts = [grid] if not split else [[sample for sample in grid if (sample["subblock"] >= 8) == bool(row)]
                                     for row in range(2)]
    vectors = []
    for part in parts:
        choices = {(sample["mv_x_qpel"], sample["mv_y_qpel"]) for sample in part}
        BASE.require(len(choices) == 1, f"MB {x} has smaller prediction units inside a partition")
        vectors.append(choices.pop())
    commits = record["mvd_context_updates"]
    messages = record["coded_motion"]
    if inferred:
        BASE.require(not split and not messages and not commits and vectors[0] == left[0] and
                     record["cabac"]["mvd"][:3] == record["cabac"]["type"][:3],
                     f"MB {x} did not inherit the committed top edge without MVD bins")
        return 0, 4, 2, vectors, [(0, 0)]

    BASE.require(len(messages) == len(vectors) and commits, f"missing original L1 motion syntax for MB {x}")
    deltas = []
    for slot, (source, vector) in enumerate(zip(messages, vectors, strict=True)):
        delta = source["mvd_x_qpel"], source["mvd_y_qpel"]
        predictor = source["predict_x_qpel"], source["predict_y_qpel"]
        BASE.require(source["list"] == 1 and source["subblock"] == slot * 8 and
                     tuple(a + b for a, b in zip(predictor, delta, strict=True)) == vector,
                     f"MB {x} partition {slot} does not match the decoded motion")
        deltas.append(delta)
    if split:
        BASE.require(left and all((message["predict_x_qpel"], message["predict_y_qpel"]) == left[slot]
                                 for slot, message in enumerate(messages)), "the split does not use the retained left edges")
        return 6, 2, 7, vectors, deltas
    return 2, 2, 4, vectors, deltas


def vectors(work, fixture, manifest, headers, log, inventory, stock, prior_receipt):
    levels, pixels = prior.samples(log)
    headers_by_au, qp_base, matrices, offsets = BASE.trace_sources(headers)
    header = headers_by_au[AU]
    pps, poc, raw_type = (header[key] for key in ("pic_parameter_set_id", "pic_order_cnt_lsb", "slice_type"))
    slice_qp = qp_base[pps] + header["slice_qp_delta"]
    BASE.require((poc, raw_type, slice_qp) == (POC, 6, 23) and header["cabac_init_idc"] == 0 and
                 header["direct_spatial_mv_pred_flag"] == header["disable_deblocking_filter_idc"] == 1,
                 "expected the original progressive first Sony B slice")
    direct_proof = json.loads(prior.DIRECT_PROOF.read_text())
    cabac = prior.syntax_window(fixture, manifest, direct_proof, inventory)
    window = prior_receipt["cabac_window_bytes"]
    BASE.require(sha256(cabac[:window]).hexdigest() == prior_receipt["cabac_window_sha256"],
                 "the split does not extend the verified nine-block CABAC prefix")
    path = work / "private-b-split-vectors.txt"
    observations = []
    left_chroma, left = 0, None
    with path.open("x") as stream:
        for x, record in enumerate(inventory):
            BASE.require(record["mb_x"] == x, "the source macroblocks must stay in raster order")
            mb_type, direction, type_commits, mvs, deltas = motion(record, left)
            left = mvs if len(mvs) == 2 else mvs * 2
            steps = record["cabac"]
            prediction = [pixels[x]["PRED", plane] for plane in range(3)]
            reconstruction = [pixels[x]["RECON", plane] for plane in range(3)]
            BASE.require([sha256(p).hexdigest() for p in prediction] == record["prediction_plane_sha256"] and
                         [sha256(p).hexdigest() for p in reconstruction] == record["reconstruction_plane_sha256"] and
                         tuple(reconstruction) == stock[x], f"MB {x} pixel oracle differs from unmodified FFmpeg")
            cbp = steps["cbp"][3]
            chroma = cbp >> 4
            cbp_context = 81 + int(left_chroma == 2) if chroma else 77 + int(left_chroma != 0)
            left_chroma = chroma
            commits = record["mvd_context_updates"]
            if x < len(prior_receipt["source_macroblocks"]):
                sealed = prior_receipt["source_macroblocks"][x]
                BASE.require(sealed["mb_x"] == x and tuple(sealed["mv_qpel"]) == mvs[0] and
                             sealed["terminate"] == steps["terminate"] and sealed["mvd_context_commits"] == len(commits),
                             f"MB {x} differs from the previous joined RTL receipt")
            print(AU, raw_type, slice_qp, int.from_bytes(cabac[:2], "big") >> 7, mb_type, direction,
                  *steps["type"][:3], *steps["mvd"][:3], *mvs[0], cabac[:8].hex(),
                  b"".join(prediction).hex(), len(commits), file=stream)
            for commit in commits:
                print(*commit, file=stream)
            print(len(cabac) - 8, cbp, steps["tx"][3], *steps["qp"][3:], *offsets[pps], file=stream)
            for phase in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*steps[phase][:3], file=stream)
            print(cabac[8:].hex(), *(matrices[pps][category].hex() for category in (7, 4, 5)),
                  b"".join(reconstruction).hex(), file=stream)
            for block in BASE.block_references(levels[x], poc, cbp):
                print(*block, file=stream)
            split = len(mvs) == 2
            bottom_mv = mvs[1] if split else (0, 0)
            bottom_delta = deltas[1] if split else (0, 0)
            print(x, *deltas[0], *steps["skip"], cbp_context, type_commits, 1, 1, 1, 1, 1,
                  int(split), *bottom_delta, *bottom_mv, file=stream)
            observations.append({"mb_x": x, "direct": bool(record["direct"]), "split_16x8": split, "right_edge_mv_qpel": left,
                                 "mv_qpel": mvs, "mvd_qpel": deltas, "mvd_context_commits": len(commits),
                                 "cabac": steps, "reconstruction_plane_sha256": record["reconstruction_plane_sha256"]})
    return path, cabac, observations


def build(work, prior_work, verilator, receipt, last_x):
    lookup = [prior_work, DIRECT.NEXT, DIRECT.RECON, BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first",
              BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC, prior.QPEL, prior.DIRECT_PROOF.parent]
    sources = []
    for name, expected in receipt["compiled_sources_sha256"].items():
        paths = [folder / name for folder in lookup if (folder / name).is_file()]
        matches = [path for path in paths if BASE.digest(path) == expected]
        BASE.require(matches, f"the nine-block RTL source differs: {name}")
        sources.append(matches[0])
    old = {path.name: path for path in sources}
    row = json.loads(ROW_PROOF.read_text())["compiled_sources_sha256"]
    BASE.require(BASE.digest(ROW_MOTION) == row[ROW_MOTION.name], "the proven row motion source differs")
    predictor = stage_predictor(work)
    BASE.require(BASE.digest(predictor) == row[predictor.name], "the proven rectangular quarter-pel predictor differs")
    staged = [stage_entropy(old["pb_b_direct_replay_top.sv"], work), stage_top(old["sony_b_direct_tb.sv"], work),
              stage_driver(old["sony_b_direct_tb.cpp"], work, last_x), stage_motion(work), predictor]
    excluded = {"pb_b_direct_replay_top.sv", "sony_b_direct_tb.sv", "sony_b_direct_tb.cpp", prior.QPEL_SOURCE.name}
    references = [source for source in sources if source.name not in excluded]
    staged.extend(source for source in references if source.suffix != ".svh")
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", work / "obj", "--top-module", TOP, f"-I{BASE.row.CABAC}", lint, *staged],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    staged.extend(source for source in references if source.suffix == ".svh")
    return work / "obj" / f"V{TOP}", {source.name: BASE.digest(source) for source in staged}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work", "prior_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--blocks", type=int, choices=(10, 11), default=11)
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    source_receipt = args.oracle_work / "sony-b-next-inventory.json"
    oracle = json.loads(source_receipt.read_text())
    receipt = json.loads(PRIOR_PROOF.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    original = json.loads(DIRECT.toprow.SEALED.read_text())
    BASE.require(BASE.digest(source_receipt) == receipt["source_inventory_sha256"] and oracle["native_au"] == AU and
                 BASE.digest(manifest_path) == original["packet_manifest_sha256"] and
                 BASE.digest(args.prefix) == oracle["native_prefix_sha256"] and
                 BASE.digest(args.reference) == original["native_reference_i420_sha256"], "expected the sealed original Sony B inputs")
    stock = prior.decode_stock(args.ffmpeg, args.prefix, manifest, args.blocks)
    cases, cabac, expected = vectors(args.work, args.fixture, manifest, args.headers, args.oracle_work / "b-next-probe.log",
                                    oracle["macroblocks"][:args.blocks], stock, receipt)
    executable, compiled = build(args.work, args.prior_work, Path(shutil.which(args.verilator) or args.verilator).resolve(),
                                 receipt, args.blocks - 1)
    evidence = []
    for gap in (0, 3):
        run = subprocess.run([executable, args.reference, cases, str(gap)], text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90)
        (args.work / f"gaps-{gap}.log").write_text(run.stdout)
        run.check_returncode()
        schedule = []
        for line in run.stdout.splitlines():
            au, x, pixels, mvd_commits, fetches, clamps, tail_commits, *stalls = map(int, line.split())
            BASE.require(au == AU and x == len(schedule) and pixels == 384 and
                         mvd_commits == expected[x]["mvd_context_commits"] and
                         (all(stalls) if gap else not any(stalls)), f"incomplete B split reconstruction at MB {x}")
            schedule.append({"mb_x": x, "prediction_samples": pixels, "reconstruction_samples": pixels,
                             "reference_fetches": fetches, "clamped_fetches": clamps, "mvd_context_commits": mvd_commits,
                             "tail_context_commits": tail_commits, "stalls": stalls})
        BASE.require(len(schedule) == args.blocks, "B split replay stopped before the expected original macroblock")
        evidence.append({"gap_cycles": gap, "macroblocks": schedule})
    output = args.work / "sony-b-split.json"
    output.write_text(json.dumps({"scope": "continuous original Sony B AU 1 through L1 split and following Direct",
                                  "native_au": AU, "physical_hardware": False, "single_slice_start_per_schedule": True,
                                  "checkpoint_seeded": False, "prior_b_run_sha256": BASE.digest(PRIOR_PROOF),
                                  "source_inventory_sha256": BASE.digest(source_receipt), "cabac_window_bytes": len(cabac),
                                  "cabac_window_sha256": sha256(cabac).hexdigest(), "compiled_sources_sha256": compiled,
                                  "source_macroblocks": expected, "observations": evidence}, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
