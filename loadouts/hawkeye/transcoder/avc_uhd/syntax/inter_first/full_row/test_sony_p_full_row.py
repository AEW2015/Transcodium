#!/usr/bin/env python3
"""Replay the complete original Sony P row through the P_8x8 branch."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
ROW = HERE.parent / "row"
sys.path.insert(0, str(ROW))
import test_sony_p_row as row
from stage_full_p_row import TOP, stage_driver, stage_entropy, stage_motion, stage_predictor, stage_top


BASE = row.BASE
SEALED = ROW / "sony-p-row-rectangular-reconstruction.json"
INVENTORY = ROW / "sony-p-row-source-inventory.json"


def build(work, verilator, row_sources):
    split, qpel = row.SPLIT, row.qpel
    prior_entropy, prior_top = BASE.stage_entropy(BASE.SYNTAX / "pb_mb_type_replay_top.sv",
                                                  BASE.MVD / "sony_first_mvd_motion_tb.sv", work)
    prior_driver = BASE.stage_driver(BASE.MOTION / "avc_uhd_inter_first_predict_tb.cpp", work)
    toprow = split.toprow
    p_entropy, p_top = toprow.stage_entropy(prior_entropy, work), toprow.stage_top(prior_top, work)
    p_driver = toprow.stage_driver(prior_driver, work)
    p_tail = toprow.stage_tail(split.RECON / "avc_cabac_inter_transform8_tail.sv", work)
    split_entropy, split_top = split.stage_entropy(p_entropy, work), split.stage_top(p_top, work)
    split_driver = split.stage_driver(p_driver, work)
    qpel_top, qpel_driver = qpel.stage_top(split_top, work), qpel.stage_driver(split_driver, work)
    row_entropy, row_top, row_driver = row.stage_entropy(split_entropy, work), row.stage_top(qpel_top, work), row.stage_driver(qpel_driver, work)
    row_predictor = row.stage_predictor(row.QPEL / "avc_uhd_inter_partition_qpel_predict.sv", work)
    row_motion = ROW / "avc_cabac_p_row_motion.sv"
    generated = {path.name: path for path in (row_entropy, row_top, row_driver, row_predictor, p_tail)}
    lookup = [ROW, row.QPEL, qpel.SPLIT, split.NEXT, split.RECON, BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first",
              BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC]
    references = []
    for name, expected in row_sources.items():
        paths = [generated[name]] if name in generated else [folder / name for folder in lookup if (folder / name).is_file()]
        BASE.require(len(paths) == 1 and BASE.digest(paths[0]) == expected, f"sealed rectangular row source differs: {name}")
        references.append(paths[0])
    sources = [stage_entropy(row_entropy, work), stage_top(row_top, work), stage_driver(row_driver, work),
               stage_predictor(row_predictor, work), stage_motion(row_motion, work)]
    sources.extend(path for path in references if path not in (row_entropy, row_top, row_driver, row_predictor, row_motion) and path.suffix != ".svh")
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", work / "obj", "--top-module", TOP, f"-I{BASE.row.CABAC}", lint, *sources],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    sources.extend(path for path in references if path.suffix == ".svh")
    return work / "obj" / f"V{TOP}", {path.name: BASE.digest(path) for path in sources}


def measure(work, executable, reference, vectors, report, contexts, prior):
    observations = []
    for gap, control in zip((0, 3), prior["observations"], strict=True):
        log = work / f"gaps-{gap}.log"
        with log.open("w") as output:
            subprocess.run([executable, reference, vectors, str(gap)], stdout=output, check=True, timeout=300)
        counts, total, prefix, stalls = Counter(), Counter(), Counter(), Counter()
        sub_case = None
        for index, line in enumerate(log.read_text().splitlines()):
            au, x, pixels, mvd, reads, clamps, tail, header_stalls, coeff_stalls, terminate_stalls, output_stalls, cycles = map(int, line.split())
            BASE.require((au, x, pixels, mvd) == (3, index, 384, len(contexts[3, index])), "unexpected original full-row replay result")
            mode = report["per_macroblock"][x]
            counts[mode["type"]] += 1
            traffic = {"reference_fetches": reads, "clamped_reference_fetches": clamps, "mvd_context_commits": mvd,
                       "header_and_residual_context_commits": tail, "model_cycles": cycles}
            total.update(traffic)
            if x < 210:
                prefix.update(traffic)
            if x == 210:
                sub_case = {"macroblock_x": 210, "subtype_context_commits": 4, "prediction_pixels_matched": pixels,
                            "reconstruction_pixels_matched": pixels, **traffic}
            stalls.update({"header": header_stalls, "residual_block": coeff_stalls,
                           "terminate": terminate_stalls, "reconstruction": output_stalls})
        BASE.require(counts == report["type_counts"] and sub_case and (all(stalls.values()) if gap else not any(stalls.values())),
                     "expected every original macroblock and both stall schedules")
        BASE.require(all(prefix[key] == control[key] for key in ("reference_fetches", "clamped_reference_fetches",
                                                                "mvd_context_commits", "header_and_residual_context_commits")),
                     "the verified 210-macroblock rectangular control traffic changed")
        observations.append({"configured_gap_cycles": gap, "macroblocks_matched": 240,
                             "prediction_pixels_matched": 92160, "reconstruction_pixels_matched": 92160,
                             "residual_blocks_matched": 3360, "partition_type_counts": dict(sorted(counts.items())),
                             **total, "macroblock_210": sub_case, "stall_cycles": dict(stalls)})
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "verified_row_work", "fixture", "headers", "prefix", "reference", "oracle_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work
    work.mkdir(mode=0o700, parents=True)
    prior = json.loads(SEALED.read_text())
    first = json.loads(row.SPLIT.toprow.SEALED.read_text())
    quarter = json.loads(row.SEALED.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    oracle_source = json.loads((args.oracle_work / "oracle-source.json").read_text())
    BASE.require(BASE.digest(args.verified_row_work / SEALED.name) == BASE.digest(SEALED) and
                 BASE.digest(args.verified_row_work / INVENTORY.name) == BASE.digest(INVENTORY) == prior["source_inventory_sha256"] and
                 BASE.digest(manifest_path) == first["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == first["native_reference_i420_sha256"] and
                 BASE.digest(args.prefix) == oracle_source["native_prefix_sha256"] == first["stock_oracle"]["native_prefix_sha256"],
                 "expected the verified rectangular control and original source inputs")
    stock = row.stock_row(args.ffmpeg, args.prefix, manifest)
    report, trace = row.inventory(args.oracle_work / "p-row-probe.log", stock, oracle_source)
    BASE.require(sha256((json.dumps(report, indent=2) + "\n").encode()).hexdigest() == BASE.digest(INVENTORY) and
                 report["first_nonrectangular_macroblock"]["subpartitions"] == ["8x8"] * 4,
                 "the original P_8x8 source conditions changed")
    shapes = {**row.SHAPES, "P_8x8": (3, (0, 4, 8, 12))}
    vectors, cabac = row.vectors(work, args.fixture, manifest, args.headers, quarter, report, trace, 240, shapes, 4)
    BASE.require(sha256(cabac[:prior["cabac_window_byte_count"]]).hexdigest() == prior["cabac_window_sha256"],
                 "native full-row bytes differ from the sealed control prefix")
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    executable, compiled = build(work, verilator, prior["compiled_sources_sha256"])
    observations = measure(work, executable, args.reference, vectors, report, trace[2], prior)
    output = work / "sony-p-complete-first-row.json"
    output.write_text(json.dumps({
        "scope": "All 240 macroblocks of original Sony AU3 P first row through live CABAC and reconstruction",
        "physical_hardware": False, "single_slice_start_per_schedule": True, "checkpoint_seeded": False,
        "sealed_210_macroblock_receipt_sha256": BASE.digest(SEALED), "source_inventory_sha256": BASE.digest(INVENTORY),
        "cabac_window_byte_count": len(cabac), "cabac_window_sha256": sha256(cabac).hexdigest(),
        "last_stock_terminate_bits_range_offset": trace[0][3, 239, "terminate"][:3],
        "stock_row_i420_sha256": sha256(stock).hexdigest(),
        "model_cycle_interval": "first macroblock transaction and slice start through the final reconstructed block and bounded input drain",
        "compiled_sources_sha256": compiled, "observations": observations,
    }, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
