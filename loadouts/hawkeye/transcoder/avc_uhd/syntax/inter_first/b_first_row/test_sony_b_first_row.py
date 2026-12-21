#!/usr/bin/env python3
"""Check all 240 original first-row B macroblocks and their live CABAC state."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from stage_b_first_row import HERE, TOP, stage_driver, stage_entropy, stage_tail, stage_top
import test_sony_b_grid as grid


BASE, RECT = grid.BASE, grid.rect
GRID = HERE.parent / "b_grid"
PRIOR = GRID / "sony-b-grid.json"


def prepare_vectors(args, manifest, rows, stock, previous):
    skipped = [row["mb_x"] for row in rows if row["skipped"]]
    BASE.require(skipped == [167], "expected the original sole B-skip at MB167")
    row = rows[167]
    steps = row["cabac"]
    BASE.require(set(steps) == {"skip", "terminate"} and steps["skip"][3] == 1 and row["direct"] and
                 row["cbp"] == row["qp_delta"] == row["nonzero_levels"] == row["transform_8x8"] == 0 and
                 row["qp"] == rows[166]["qp"] and not row["coded_motion"] and not row["mvd_context_updates"],
                 "source B-skip contains unexpected type, motion, header or coefficient syntax")
    # The shared differential vector has fixed slots for each arithmetic checkpoint.
    # B-skip consumes none of those phases and all slots use its post-skip state.
    no_bins = {name: steps["skip"][:3] for name in ("type", "mvd", "cbp", "tx", "qp", "residual")}
    normalized = [*rows[:167], {**row, "skipped": 0, "cabac": {**steps, **no_bins}}, *rows[168:]]
    cases, cabac, evidence = grid.vectors(args, manifest, normalized, stock, previous)
    evidence[167].update({"skipped": True, "skip": steps["skip"], "qp": row["qp"],
                          "type_subtype_mvd_residual_context_commits": 0})
    evidence[168]["skip"] = rows[168]["cabac"]["skip"]
    BASE.require(steps["skip"][4] == 25 and evidence[168]["skip"][4] == 24,
                 "the next original macroblock must use the previous skipped-neighbor context")
    return cases, cabac, evidence


def build(args, receipt):
    direct = RECT.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.grid_work, args.rect_work, args.split_work, GRID, direct.NEXT, direct.RECON, BASE.MVD,
              BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first", BASE.AVC, BASE.AVC / "residual",
              BASE.row.CABAC, RECT.split.prior.QPEL, RECT.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in receipt["compiled_sources_sha256"].items():
        matching = [folder / name for folder in lookup if (folder / name).is_file() and BASE.digest(folder / name) == expected]
        BASE.require(matching, f"seal does not match the grid replay source {name}")
        sources[name] = matching[0]
    work = args.work
    staged = [stage_entropy(sources.pop("pb_b_grid_replay_top.sv"), work),
              stage_top(sources.pop("sony_b_grid_tb.sv"), work),
              stage_driver(sources.pop("sony_b_grid_tb.cpp"), work, args.blocks - 1),
              stage_tail(sources.pop("avc_cabac_toprow_inter_tail.sv"), work)]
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


def run_schedules(args, executable, vectors, expected):
    checkpoints = {30, 32, 167, 168, 200, 216, 232, 235, args.blocks - 1}
    fields = ("prediction_samples", "reconstruction_samples", "reference_fetches", "clamped_fetches",
              "mvd_context_commits", "tail_context_commits")
    observations = []
    for gap in (0, 3):
        run = subprocess.run([executable, args.reference, vectors, str(gap)], text=True, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=180)
        (args.work / f"gaps-{gap}.log").write_text(run.stdout)
        run.check_returncode()
        schedule = []
        for line in run.stdout.splitlines():
            au, x, pixels, mvd_commits, fetches, clamps, tail_commits, *stalls = map(int, line.split())
            BASE.require(au == RECT.split.AU and x == len(schedule) and pixels == 384 and
                         mvd_commits == expected[x]["mvd_context_commits"] and (all(stalls) if gap else not any(stalls)) and
                         (x != 167 or tail_commits == 0), f"incomplete B prediction or reconstruction at MB {x}")
            schedule.append(dict(zip(fields, (pixels, pixels, fetches, clamps, mvd_commits, tail_commits), strict=True)) |
                            {"mb_x": x, "stalls": stalls})
        BASE.require(len(schedule) == args.blocks, "live B row stopped before the requested endpoint")
        observations.append({"gap_cycles": gap, "macroblocks": len(schedule),
                             **{key: sum(row[key] for row in schedule) for key in fields},
                             "verilator_log_sha256": BASE.digest(args.work / f"gaps-{gap}.log"),
                             "checkpoints": [row for row in schedule if row["mb_x"] in checkpoints]})
    return observations, [row for row in expected if row["mb_x"] in checkpoints]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work", "split_work", "rect_work", "grid_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--blocks", type=int, default=240)
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    inventory = json.loads(RECT.INVENTORY.read_text())
    inventory_path = args.oracle_work / "sony-b-next-inventory.json"
    oracle = json.loads(inventory_path.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    original = json.loads(RECT.split.DIRECT.toprow.SEALED.read_text())
    BASE.require(169 <= args.blocks <= 240 and BASE.digest(inventory_path) == inventory["source_inventory_sha256"] and
                 BASE.digest(args.prefix) == oracle["native_prefix_sha256"] and
                 BASE.digest(manifest_path) == oracle["packet_manifest_sha256"] == original["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == original["native_reference_i420_sha256"], "expected the original Sony B row")
    receipt = json.loads(PRIOR.read_text())
    stock = RECT.split.prior.decode_stock(args.ffmpeg, args.prefix, manifest, args.blocks)
    rows, restored = RECT.complete_contexts(args, oracle)
    vectors, cabac, expected = prepare_vectors(args, manifest, rows, stock, receipt)
    executable, compiled = build(args, receipt)
    observations, checkpoints = run_schedules(args, executable, vectors, expected)
    output = args.work / "sony-b-first-row.json"
    output.write_text(json.dumps({"scope": "original Sony B first row including B-skip, four L1 8x8 partitions and chroma-only residual",
                                  "native_au": RECT.split.AU, "physical_hardware": False, "macroblocks": args.blocks,
                                  "single_slice_start_per_schedule": True, "checkpoint_seeded": False,
                                  "earlier_grid_receipt_sha256": BASE.digest(PRIOR), "cabac_window_bytes": len(cabac),
                                  "row_inventory_sha256": BASE.digest(RECT.INVENTORY), "cabac_window_sha256": sha256(cabac).hexdigest(),
                                  "restored_repeated_mvd_contexts": restored, "compiled_sources_sha256": compiled,
                                  "source_checkpoints": checkpoints, "observations": observations}, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
