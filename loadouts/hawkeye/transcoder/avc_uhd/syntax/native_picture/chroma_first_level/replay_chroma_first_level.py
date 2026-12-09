#!/usr/bin/env python3
"""Measure one earlier chroma first-level admission on the exact native replay."""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys

from stage_chroma_first_level import BASE, BASE_SHA, HERE, OWNER, owner

sys.path.insert(0, str(HERE.parent / "chroma_sign_first"))
from replay_chroma_sign_first import CONTROL, CONTROL_SHA, COUNTERS, LUMA8_COUNTERS, QUEUE, build_or_reuse
from replay_chroma_sign_first import lint, locate_sources, native_inputs, no_offer_checks, overlap, read_cbf_counters, sign, verify_native


DIRECTED = HERE / "sony-au0-chroma-first-level-directed.json"
DIRECTED_SHA = "dbce939a3befe415a0874c72690a626cc671262ab5282c5548076830a9c64121"
MONITOR = HERE / "au0_chroma_first_level_monitor.sv"
EARLY = ("dc_early_starts", "ac_early_starts", "registered_fallbacks", "inferred_terminal_maps")


def stage(args, baseline):
    paths = locate_sources(args, baseline["source_sha256"])
    replacement = args.output / OWNER
    replacement.write_bytes(owner(paths[OWNER].read_bytes()))
    paths[OWNER] = replacement
    paths[MONITOR.name] = MONITOR
    manifest = {"chroma_control_sha256": BASE_SHA, "sha256": {name: sign.digest(path) for name, path in paths.items()}}
    (args.output / "source-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return paths


def replay(args, baseline, paths, vectors, vcl, control, profile, stock, free):
    directed = json.loads(DIRECTED.read_text())
    sign.require(sign.digest(DIRECTED) == DIRECTED_SHA and directed["control_sha256"] == BASE_SHA and
                 directed["source_sha256"][OWNER] == sign.digest(paths[OWNER]),
                 "directed early chroma proof uses different worker source")
    model, compiled, memory, resources = build_or_reuse(args, paths)
    data = sign.replay(args.output, model, vectors, vcl, control, profile, stock)
    terminal = verify_native(data, baseline, vcl)
    counts, phases = overlap(args.output / "header-lookahead.log")
    queue = sign.counters(args.output / "chroma-elastic.log", QUEUE)
    pairs, writes = map(int, (args.output / "i16-pair.log").read_text().split())
    matched = data["matching_macroblocks"]
    sign.require(pairs == writes == baseline["i16_normalized_pairs"] and all(value == matched for value in list(counts.values())[:5]) and
                 queue["accepted_blocks"] == queue["retired_blocks"] == matched * 10,
                 "early chroma changed paired commits, header ownership or planar retirements")
    buckets, raw = sign.part(data["slice_cycles"], args.output / "residual-issue-monitor.log")
    classes, _ = sign.read_classes(args.output / "lookup-classes.log")
    cbf = read_cbf_counters(args.output / "cbf-hot.log")
    luma8 = sign.counters(args.output / "luma8-sign-first.log", LUMA8_COUNTERS)
    chroma = sign.counters(args.output / "chroma-sign-first.log", COUNTERS)
    luma_trace = sign.digest(args.output / "luma8-decision-trace.log")
    chroma_trace = sign.digest(args.output / "chroma-decision-trace.log")
    sign.require(cbf == baseline["cbf"] and luma8 == baseline["luma8_sign_successors"] and chroma == baseline["chroma_sign_successors"] and
                 luma_trace == baseline["luma8_decision_trace_sha256"] and chroma_trace == baseline["chroma_decision_trace_sha256"],
                 "early chroma changed CBF, LUMA8 or chroma logical operation coverage")
    sign.require(sum(row["lookups"] for row in classes.values()) == raw["lookup_cycles"] and
                 all(row["decision_requests"] == baseline["residual_lookup_classes"][name]["decision_requests"]
                     for name, row in classes.items()), "early chroma changed logical bin accounting")
    early = sign.counters(args.output / "chroma-first-level.log", EARLY)
    families = baseline["chroma_families"]
    sign.require(early["dc_early_starts"] == families["dc"]["coded_blocks"] and early["ac_early_starts"] == families["ac"]["coded_blocks"] and
                 early["registered_fallbacks"] == 0 and early["inferred_terminal_maps"] > 0,
                 "early chroma launch did not cover every original coded block")
    saved = baseline["slice_cycles"] - data["slice_cycles"]
    delta = {name: baseline["bridge_cycle_partition"][name] - value for name, value in buckets.items()}
    sign.require(sum(delta.values()) == saved, "native first-level cycle accounting does not balance")
    result = {**data, "schema": "hawkeye-sony-au0-vcl4-chroma-first-level-v1", "physical": False,
              "native_au": 0, "native_vcl": 4, "gap_cycles": sign.GAP, "chroma_control_sha256": BASE_SHA,
              "source_sha256": compiled, "source_vectors_sha256": sign.digest(vectors), "directed_sha256": DIRECTED_SHA,
              "original_positive_terminate": terminal, "phase_cycles": phases, "lookahead": counts, "queue": queue,
              "i16_normalized_pairs": pairs, "cbf": cbf, "luma8_sign_successors": luma8, "chroma_sign_successors": chroma,
              "luma8_decision_trace_sha256": luma_trace, "chroma_decision_trace_sha256": chroma_trace, "chroma_first_level": early,
              "baseline_slice_cycles": baseline["slice_cycles"], "cycles_saved": saved,
              "remaining_cycles_to_32_hz_slot": data["slice_cycles"] - sign.BUDGET,
              "clocks_below_30_hz_slot": 125_000_000 // 30 - data["slice_cycles"],
              "bridge_cycle_partition": buckets, "bridge_cycle_savings": delta, "residual_lookup_classes": classes,
              "build_resources": resources, "build_mem_available_before_compile_kib": memory,
              "disk_free_at_admission_bytes": free, **no_offer_checks(args.output, buckets)}
    (args.output / "sony-au0-chroma-first-level-vcl4.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"VCL4 {data['slice_cycles']:,} clocks, saved {saved:,} with {early}", flush=True)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--sources", nargs="+", type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--action", choices=("stage", "lint", "replay"), default="stage")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--reserve-available-gib", type=float, default=12)
    parser.add_argument("--min-disk-gib", type=float, default=8)
    parser.add_argument("--reuse-linked", type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    sign.require(sign.digest(BASE) == BASE_SHA, "sealed chroma turnover control differs")
    baseline = json.loads(BASE.read_text())
    _, *native = native_inputs(args, CONTROL, CONTROL_SHA)
    args.output.mkdir(mode=0o700)
    paths = stage(args, baseline)
    if args.action == "lint":
        lint(args, paths)
    if args.action == "replay":
        replay(args, baseline, paths, *native)
    print(f"{args.action} accepted {len(paths)} sources in {args.output}", flush=True)
