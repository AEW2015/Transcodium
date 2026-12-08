#!/usr/bin/env python3
"""Replay the exact unchanged Sony B AU 1 first slice through its terminate bin."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

from probe_b_slice import BLOCK_COUNT, KNOWN_RTL, ORACLE_LOG, WORK_INVENTORY, stock_pixels, unsupported


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "b_raster"))
import test_sony_b_raster as raster
from stage_b_raster import ENTROPY, TOP, change


BASE, RECT = raster.BASE, raster.RECT
SOURCE = HERE / "sony-b-slice-source.json"
COUNTERS = ("prediction_samples", "reconstruction_samples", "reference_fetches", "clamped_fetches",
            "mvd_context_commits", "tail_context_commits")


def wider_counters(source, work):
    text = source.read_text()
    alignment = "  " if source.stem == ENTROPY else " "
    for name in ("bits_read", "context_updates"):
        text = change(text, f"output logic [15:0]{alignment}{name},", f"output logic [31:0]{alignment}{name},")
    path = work / source.name
    path.write_text(text)
    return path


def stage_driver(source, work, count):
    text = change(source.read_text(), "constexpr unsigned last_macroblock = 479;", f"constexpr unsigned last_macroblock = {count - 1};")
    text = change(text, "check(!end_seen && !dut.end_error && !dut.end_of_slice && cabac() == sample.end_state,",
                  f"""const bool original_terminates = sample.x == {BLOCK_COUNT - 1};
                check(!end_seen && !dut.end_error && dut.end_of_slice == original_terminates && cabac() == sample.end_state,""")
    path = work / source.name
    path.write_text(text)
    return path


def build(args, receipt):
    direct = RECT.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.raster_work, args.grid_work, raster.first.GRID, raster.MOTION_SOURCE.parent, direct.NEXT, direct.RECON,
              BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first", BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC,
              RECT.split.prior.QPEL, RECT.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in receipt["compiled_source_sha256"].items():
        matching = [folder / name for folder in lookup if (folder / name).is_file() and BASE.digest(folder / name) == expected]
        BASE.require(matching, f"seal does not match the raster source {name}")
        sources[name] = matching[0]
    work = args.work
    staged = [wider_counters(sources.pop(f"{ENTROPY}.sv"), work), wider_counters(sources.pop(f"{TOP}.sv"), work),
              stage_driver(sources.pop(f"{TOP}.cpp"), work, args.blocks)]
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


def measure(args, executable, vectors, rows, previous):
    observations = []
    for gap, control in zip((0, 3), previous["observations"], strict=True):
        log = args.work / f"gaps-{gap}.log"
        with log.open("x") as output:
            subprocess.run([executable, args.reference, vectors, str(gap)], stdout=output,
                           stderr=subprocess.STDOUT, check=True, timeout=720)
        prefix, added = Counter(), Counter()
        for address, line in enumerate(log.read_text().splitlines()):
            au, x, pixels, mvd, fetches, clamps, tail, *stalls = map(int, line.split())
            BASE.require(au == RECT.split.AU and x == address and pixels == 384 and mvd == len(rows[address]["mvd_context_updates"]) and
                         (not rows[address]["skipped"] or tail == 0) and (all(stalls) if gap else not any(stalls)),
                         f"incomplete live slice replay at MB {address}")
            counters = prefix if x < previous["macroblocks"] else added
            counters.update(dict(zip(COUNTERS, (pixels, pixels, fetches, clamps, mvd, tail), strict=True)))
        BASE.require(prefix["prediction_samples"] + added["prediction_samples"] == 384 * args.blocks and
                     all(prefix[key] == control["first_row"][key] + control["added_row"][key] for key in COUNTERS),
                     "slice replay does not preserve both sealed rows or stopped before the endpoint")
        observations.append({"gap_cycles": gap, "macroblocks": args.blocks,
                             "two_row_control": dict(prefix), "additional": dict(added),
                             "total": {key: prefix[key] + added[key] for key in COUNTERS},
                             "verilator_log_sha256": BASE.digest(log)})
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work", "grid_work", "raster_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--blocks", type=int, default=BLOCK_COUNT)
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    source_receipt = json.loads(SOURCE.read_text())
    original = json.loads(RECT.split.prior.DIRECT_PROOF.read_text())
    original_reference = json.loads(RECT.split.DIRECT.toprow.SEALED.read_text())
    inventory_path = args.oracle_work / WORK_INVENTORY
    inventory = json.loads(inventory_path.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    previous = json.loads(KNOWN_RTL.read_text())
    BASE.require(previous["macroblocks"] < args.blocks <= source_receipt["supported_contiguous_prefix_macroblocks"] and
                 BASE.digest(inventory_path) == source_receipt["source_inventory_sha256"] and
                 BASE.digest(args.prefix) == inventory["native_prefix_sha256"] and
                 BASE.digest(manifest_path) == inventory["packet_manifest_sha256"] == original_reference["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == original_reference["native_reference_i420_sha256"], "expected the original Sony B slice")
    rows = inventory["macroblocks"][:args.blocks]
    stock = stock_pixels(args.ffmpeg, args.prefix, manifest, (args.blocks + raster.COLUMNS - 1) // raster.COLUMNS)
    for index, row in enumerate(rows):
        BASE.require(not unsupported(row) and [sha256(plane).hexdigest() for plane in stock[index]] == row["reconstruction_plane_sha256"],
                     f"original MB {index} leaves the sealed L1 raster scope or differs from stock FFmpeg")
    # Reuse the sealed raster vector writer with the longer, source-pinned oracle.
    alias = args.work / "oracle"
    alias.mkdir()
    (alias / raster.ORACLE_LOG).symlink_to(args.oracle_work / ORACLE_LOG)
    raster_args = argparse.Namespace(**{**vars(args), "oracle_work": alias})
    bound = {"cabac_window_bytes": previous["original_cabac_window_bytes"],
             "cabac_window_sha256": previous["original_cabac_window_sha256"]}
    vectors, cabac = raster.vectors(raster_args, original, rows, manifest, bound)
    executable, compiled = build(args, previous)
    observations = measure(args, executable, vectors, rows, previous)
    output = args.work / "sony-b-slice.json"
    output.write_text(json.dumps({"native_au": RECT.split.AU, "physical_hardware": False, "macroblocks": args.blocks,
                                  "single_slice_start_per_schedule": True, "checkpoint_seeded": False,
                                  "original_cabac_window_bytes": len(cabac), "original_cabac_window_sha256": sha256(cabac).hexdigest(),
                                  "last_terminate": rows[-1]["cabac"]["terminate"], "prior_two_row_sha256": BASE.digest(KNOWN_RTL),
                                  "source_inventory_sha256": BASE.digest(SOURCE), "compiled_source_sha256": compiled,
                                  "observations": observations}, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
