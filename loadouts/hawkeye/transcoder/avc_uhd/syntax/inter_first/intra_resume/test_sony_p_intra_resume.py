#!/usr/bin/env python3
"""Verify that Sony AU3 resumes native P reconstruction after its first I_8x8."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
HANDOFF = HERE.parent / "intra_handoff"
sys.path.insert(0, str(HANDOFF))
import test_sony_p_intra8 as handoff
from stage_resume import stage_driver, stage_edges, stage_entropy, stage_motion, stage_top, widen_checkpoints

BASE = handoff.BASE
RASTER = handoff.raster
TARGET = handoff.TARGET


def extend_sources(work, sources):
    sources = handoff.extend_sources(work, sources)
    stage_entropy(work / "pb_p_raster_replay_top.sv")
    stage_top(work / "sony_p_raster_tb.sv")
    stage_driver(work, TARGET)
    widen_checkpoints(work)
    return [
        stage_motion(path, work) if path.name == "avc_cabac_p_raster_motion.sv" else
        stage_edges(path, work) if path.name == "avc_uhd_raster_pixel_edges.sv" else path
        for path in sources
    ]


def source_boundary(log_path, count, last_row):
    """Find the first subsequent source macroblock outside this worker's supported set."""
    log = log_path.read_text()
    stages, _, _, _, _, _ = RASTER.SPLIT.read_probe(log_path)
    types = dict((int(address), kind) for address, kind in re.findall(r"HAWKEYE_P_ROW_TYPE (\d+) (\S+)", log))
    skip = {int(address) for address in re.findall(r"HAWKEYE_P_RASTER_SKIP (\d+)", log)}
    subtype = {(int(address), int(part)): shape
               for address, part, shape in re.findall(r"HAWKEYE_P_ROW_SUBPART (\d+) (\d+) (\S+)", log)}
    for address in range(count, 240 * (last_row + 1)):
        name = types.get(address, "P_Skip" if address in skip else None)
        if name is None:
            continue
        tx = stages.get((3, address, "tx"))
        cbp = stages.get((3, address, "cbp"))
        subparts = [subtype.get((address, index)) for index in range(4)] if name == "P_8x8" else None
        if (name not in ("P_Skip", *RASTER.SHAPES)
                or (subparts is not None and any(shape != "8x8" for shape in subparts))
                or (cbp and tx and cbp[3] & 15 and not tx[3])):
            return {"address": address, "xy": [address % 240, address // 240], "source_type": name,
                    "transform_8x8": tx[3] if tx else None, "coded_block_pattern": cbp[3] if cbp else 0,
                    "subparts": subparts}
        end = stages.get((3, address, "terminate"))
        if end and end[3]:
            return {"address": address, "xy": [address % 240, address // 240], "source_type": "slice_end",
                    "source_terminate_bits_range_offset": end[:3]}
    return None


def measure(work, executable, reference, vectors, target, cases, count, sealed, *, control=None):
    observations = []
    for gap, baseline in zip((0, 3), sealed["observations"], strict=True):
        run_log = work / f"gaps-{gap}.log"
        with run_log.open("w") as stream:
            subprocess.run([executable, reference, vectors, str(gap), target], stdout=stream, check=True, timeout=300)
        lines = run_log.read_text().splitlines()
        BASE.require(len(lines) == count, "replay skipped a native macroblock")
        label, *fields = lines[TARGET].split()
        address, pixels, blocks, edges, _, _ = map(int, fields)
        BASE.require(label == "INTRA" and (address, pixels, blocks, edges) ==
                     (TARGET, baseline["target_reconstruction_samples_matched"], baseline["target_residual_blocks_matched"],
                      baseline["target_causal_edge_samples_matched"]), "sealed intra output changed in resumed slice")
        results, control_metrics = Counter(), Counter()
        control_count = control["continuous_macroblocks"] if control is not None else 0
        for index, line in enumerate(lines):
            if index == TARGET:
                continue
            au, address, pixels, motion_commits, fetches, clamps, tail_commits, _, _, _, _, cycles = map(int, line.split())
            BASE.require((au, address, pixels, motion_commits) == (3, index, 384, len(cases[index]["updates"])),
                         "native P raster continuity differs")
            if index > TARGET:
                metrics = {"reference_fetches": fetches, "clamped_reference_fetches": clamps,
                           "motion_context_commits": motion_commits, "syntax_context_commits": tail_commits, "model_cycles": cycles}
                results.update(metrics)
                if index < control_count:
                    control_metrics.update(metrics)
        if control is not None:
            control_observation = next(result for result in control["observations"] if result["configured_gap_cycles"] == gap)
            BASE.require(dict(control_metrics) == control_observation["resumed_p_metrics"],
                         "sealed intra resume metrics changed")
        observations.append({"configured_gap_cycles": gap, "macroblocks_matched": count,
                             "resumed_p_macroblocks_matched": count - TARGET - 1,
                             "resumed_p_prediction_samples_matched": (count - TARGET - 1) * 384,
                             "resumed_p_reconstruction_samples_matched": (count - TARGET - 1) * 384,
                             "resumed_p_residual_slots_matched": (count - TARGET - 1) * 14,
                             "published_intra_edge_samples_matched": 64 if count > TARGET + 240 else 32,
                             "resumed_p_metrics": dict(results)})
    return observations


def source_intra_handoff(log, address):
    stages, levels, _, _, _, _ = RASTER.SPLIT.read_probe(log)
    previous = stages[3, address - 1, "terminate"][:3]
    names = {"skip": "skip", "type": "type", "post_intra_modes": "mvd", "cbp": "cbp",
             "transform_size": "tx", "qp": "qp", "residual": "residual", "terminate": "terminate"}
    checkpoints = {name: stages[3, address, source] for name, source in names.items()}
    checkpoints["post_intra_modes"] = checkpoints["post_intra_modes"][:3]
    left = stages[3, address - 1, "tx"][3]
    top = stages[3, address - 240, "tx"][3]
    return {"previous_mb_terminate": previous, "source_cabac_checkpoints": checkpoints,
            "source_transform_context": 399 + left + top,
            "source_nonzero_levels": [[*key[1:], value] for key, value in sorted(levels[3, address].items())]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    oracle = parser.add_mutually_exclusive_group(required=True)
    oracle.add_argument("--oracle-work", type=lambda value: Path(value).resolve())
    oracle.add_argument("--ffmpeg-archive", type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--count", type=int, default=1200)
    parser.add_argument("--control", type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    work = args.work
    work.mkdir(mode=0o700, parents=True)
    count = args.count
    BASE.require(TARGET + 2 <= count < 3840, "select a native continuation before the first source slice boundary")
    control = json.loads(args.control.read_text()) if args.control else None
    BASE.require(control is None or control["continuous_macroblocks"] < count, "control must cover an earlier native prefix")
    sealed_path = HANDOFF / "sony-p-intra8-handoff.json"
    sealed = json.loads(sealed_path.read_text())
    first_row = json.loads(RASTER.FIRST_ROW.read_text())
    origin = json.loads(RASTER.SPLIT.toprow.SEALED.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    BASE.require(BASE.digest(manifest_path) == origin["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == origin["native_reference_i420_sha256"] and
                 BASE.digest(args.prefix) == origin["stock_oracle"]["native_prefix_sha256"], "expected verified original inputs")
    rows = (count + 239) // 240
    last_oracle_row = 15
    if args.oracle_work is None:
        args.oracle_work = work / "oracle"
        args.oracle_work.mkdir()
        RASTER.probe(args.oracle_work, args.ffmpeg_archive, args.prefix, last_oracle_row, modify_cabac=handoff.instrument)
    oracle = json.loads((args.oracle_work / "oracle-source.json").read_text())
    BASE.require(oracle["ffmpeg_archive_sha256"] == origin["stock_oracle"]["ffmpeg_archive_sha256"] and
                 oracle["native_prefix_sha256"] == BASE.digest(args.prefix), "resume oracle is unpinned")
    log = args.oracle_work / "p-raster-probe.log"
    terminal = (last_oracle_row + 1) * 240 - 1
    BASE.require(f"HAWKEYE_NEXT_CABAC 3 {terminal} terminate " in log.read_text(),
                 "expected pinned stock trace through the final source macroblock of the first slice")
    stock = RASTER.stock_rows(args.ffmpeg, args.prefix, manifest, rows)
    cases = RASTER.source_cases(log, stock, TARGET)
    target, checkpoint = handoff.private_target(work, log, stock, rows, args.headers)
    BASE.require(json.loads(json.dumps(checkpoint)) == sealed["target"], "sealed embedded intra source checkpoint changed")
    cases.append({"name": "I_8x8", "cbp": checkpoint["source_cabac_checkpoints"]["cbp"][3], "transform": 1})
    cases.extend(RASTER.source_cases(log, stock, count, start=TARGET + 1))
    vectors, cabac = RASTER.vectors(work, args.fixture, manifest, args.headers, cases, first_row, count,
                                    separate_addresses=(TARGET,))
    prior_bytes = sealed["cabac_window_byte_count"]
    BASE.require(sha256(cabac[:prior_bytes]).hexdigest() == sealed["cabac_window_sha256"],
                 "the continued source changed the sealed CABAC prefix")
    if control is not None:
        control_bytes = control["cabac_window_byte_count"]
        BASE.require(sha256(cabac[:control_bytes]).hexdigest() == control["cabac_window_sha256"] and
                     control["stock_oracle"] == oracle, "sealed resume control changed the native CABAC or oracle")
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    executable, compiled = RASTER.build(work, verilator, first_row["compiled_sources_sha256"], count,
                                        extend_sources=extend_sources)
    observations = measure(work, executable, args.reference, vectors, target, cases, count, sealed, control=control)
    first_p = cases[TARGET + 1]
    receipt = {
        "schema": "hawkeye-sony-native-p-intra-resume-v1", "result": "PASS",
        "verified_access_unit": 3, "continuous_macroblocks": count,
        "sealed_intra_handoff_sha256": BASE.digest(sealed_path), "stock_oracle": oracle,
        "cabac_window_byte_count": len(cabac), "cabac_window_sha256": sha256(cabac).hexdigest(),
        "first_resumed_p": {"address": TARGET + 1, "type": first_p["name"], "effective_motion": first_p["motion"][0],
                            "stock_cabac_checkpoints": first_p["boundaries"]},
        "resumed_p_source_types": dict(sorted(Counter(case["name"] for case in cases[TARGET + 1:]).items())),
        "next_unsupported_source_macroblock": source_boundary(log, count, last_oracle_row),
        "observations": observations, "compiled_sources_sha256": compiled,
        "integration_sources_sha256": {name: BASE.digest(HERE / name) for name in ("stage_resume.py", "verify_intra_publication.inc")},
    }
    if control is not None:
        receipt["sealed_resume_control_sha256"] = BASE.digest(args.control)
        receipt["integration_sources_sha256"][Path(__file__).name] = BASE.digest(Path(__file__))
        boundary = receipt["next_unsupported_source_macroblock"]
        if boundary and boundary["source_type"] == "I_NxN":
            receipt["next_intra_source_handoff"] = source_intra_handoff(log, boundary["address"])
    result = work / "sony-p-intra-resume.json"
    result.write_text(json.dumps(receipt, indent=2) + "\n")
    print(result)


if __name__ == "__main__":
    main()
