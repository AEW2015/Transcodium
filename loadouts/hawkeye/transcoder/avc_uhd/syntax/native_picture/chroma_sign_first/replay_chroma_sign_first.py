#!/usr/bin/env python3
"""Measure native paired Sony VCL4 with only chroma SIGN-to-FIRST turnover."""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys

from stage_chroma_sign_first import HERE, OWNER, replacements

sys.path[:0] = [str(HERE.parent / name) for name in ("header_lookahead", "cbf_hot", "luma8_sign_first")]
from replay_cbf_hot import read_counters as read_cbf_counters
from replay_header_lookahead import CONTROL, CONTROL_SHA, QUEUE, build_or_reuse, lint, locate_sources, native_inputs
from replay_header_lookahead import no_offer_checks, overlap, sign, verify_native
from replay_luma8_sign_first import COUNTERS as LUMA8_COUNTERS


PAIRED_SHA = "f77937fbb5dd1eedb4a8ad0a7c06ef7ffa6ade8f262e49aad466d8c4664e0362"
BASE = HERE.parent / "luma8_sign_first/sony-au0-luma8-sign-first-cbf-vcl4.json"
BASE_SHA = "001ac179b311a487e537c778e4e3d354e99be523241fcd388a32cef30e47a425"
CENSUS = HERE / "sony-au0-vcl4-chroma-continuations.json"
CENSUS_SHA = "ef290c32781bdc952ec7e40fb02f24418801b7bdd146b1a67526cc60060223aa"
DIRECTED = HERE / "sony-au0-chroma-sign-first-directed.json"
DIRECTED_SHA = "f6c14f7d1fd7dee8c8bbeb17223c3536496b475d9e57306110f9f37a7056927d"
MONITOR = HERE / "au0_chroma_sign_first_monitor.sv"
COUNTERS = ("dc_offers", "ac_offers", "accepted", "direct_arithmetic_commands", "authoritative_context_checks", "decision_rows")


def stage(args, baseline):
    paths = locate_sources(args, baseline["source_sha256"])
    for name, data in replacements(paths[OWNER].read_bytes()).items():
        path = args.output / name
        path.write_bytes(data)
        paths[name] = path
    paths[MONITOR.name] = MONITOR
    manifest = {"combined_control_sha256": BASE_SHA, "sha256": {name: sign.digest(path) for name, path in paths.items()}}
    (args.output / "source-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return paths


def replay(args, baseline, paths, vectors, vcl, control, profile, stock, free):
    source = json.loads(CENSUS.read_text())
    directed = json.loads(DIRECTED.read_text())
    sign.require(sign.digest(CENSUS) == CENSUS_SHA and sign.digest(DIRECTED) == DIRECTED_SHA and
                 source["vectors_sha256"] == sign.digest(vectors) and source["matched_macroblock_boundaries"] == 4080 and
                 source["ending_position"] == baseline["original_positive_terminate"][1:4] and
                 directed["control_sha256"] == PAIRED_SHA and directed["source_sha256"][OWNER] == sign.digest(paths[OWNER]),
                 "chroma source census or directed source differs from the native run")
    model, compiled, memory, resources = build_or_reuse(args, paths)
    data = sign.replay(args.output, model, vectors, vcl, control, profile, stock)
    terminal = verify_native(data, baseline, vcl)
    counts, phases = overlap(args.output / "header-lookahead.log")
    queue = sign.counters(args.output / "chroma-elastic.log", QUEUE)
    pairs, writes = map(int, (args.output / "i16-pair.log").read_text().split())
    matched = data["matching_macroblocks"]
    sign.require(pairs == writes == baseline["i16_normalized_pairs"] and
                 all(value == matched for value in list(counts.values())[:5]) and
                 queue["accepted_blocks"] == queue["retired_blocks"] == matched * 10,
                 "chroma chaining changed paired commits, syntax ownership or planar retirements")
    buckets, raw = sign.part(data["slice_cycles"], args.output / "residual-issue-monitor.log")
    classes, _ = sign.read_classes(args.output / "lookup-classes.log")
    observed = sign.counters(args.output / "chroma-sign-first.log", COUNTERS)
    families = source["chroma_families"]
    trace = sign.digest(args.output / "chroma-decision-trace.log")
    sign.require(trace == source["chroma_decision_trace_sha256"] and
                 observed["decision_rows"] == classes["chroma_levels"]["decision_requests"] == sum(row["decision_rows"] for row in families.values()) and
                 observed["accepted"] == sum(row["within_block_continuations"] for row in families.values()) and
                 all(observed[f"{family}_offers"] == stats["within_block_continuations"] for family, stats in families.items()) and
                 observed["direct_arithmetic_commands"] > 0 and observed["authoritative_context_checks"] > 0,
                 "native chroma chain omitted or reordered an original command or adaptation")
    sign.require(sum(row["lookups"] for row in classes.values()) == raw["lookup_cycles"] and
                 all(row["decision_requests"] == baseline["residual_lookup_classes"][name]["decision_requests"]
                     for name, row in classes.items()), "joined chroma logic changed logical bin accounting")
    cbf = read_cbf_counters(args.output / "cbf-hot.log")
    luma8 = sign.counters(args.output / "luma8-sign-first.log", LUMA8_COUNTERS)
    luma8_trace = sign.digest(args.output / "luma8-decision-trace.log")
    sign.require(luma8 == baseline["luma8_sign_successors"] and luma8_trace == baseline["luma8_decision_trace_sha256"] and
                 all(all(count == baseline["cbf"][name][key] for key, count in bank.items()) for name, bank in cbf.items()),
                 "chroma chaining changed the sealed LUMA8 or CBF source coverage")
    saved = baseline["slice_cycles"] - data["slice_cycles"]
    delta = {name: baseline["bridge_cycle_partition"][name] - value for name, value in buckets.items()}
    sign.require(sum(delta.values()) == saved, "native chroma cycle accounting does not balance")
    result = {**data, "schema": "hawkeye-sony-au0-vcl4-chroma-sign-first-v1", "physical": False,
              "native_au": 0, "native_vcl": 4, "gap_cycles": sign.GAP, "paired_control_sha256": PAIRED_SHA,
              "combined_control_sha256": BASE_SHA, "luma8_sign_successors": luma8, "luma8_decision_trace_sha256": luma8_trace, "cbf": cbf,
              "source_sha256": compiled, "source_vectors_sha256": sign.digest(vectors), "source_census_sha256": CENSUS_SHA,
              "directed_sha256": DIRECTED_SHA, "chroma_decision_trace_sha256": trace, "chroma_sign_successors": observed,
              "chroma_families": families, "original_positive_terminate": terminal, "phase_cycles": phases, "lookahead": counts,
              "queue": queue, "i16_normalized_pairs": pairs, "baseline_slice_cycles": baseline["slice_cycles"], "cycles_saved": saved,
              "remaining_cycles_to_32_hz_slot": data["slice_cycles"] - sign.BUDGET,
              "bridge_cycle_partition": buckets, "bridge_cycle_savings": delta, "residual_lookup_classes": classes,
              "build_resources": resources, "build_mem_available_before_compile_kib": memory,
              "disk_free_at_admission_bytes": free, **no_offer_checks(args.output, buckets)}
    (args.output / "sony-au0-chroma-sign-first-vcl4.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"VCL4 {data['slice_cycles']:,} clocks, saved {saved:,} versus combined CBF/LUMA8; {observed}", flush=True)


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
    sign.require(sign.digest(BASE) == BASE_SHA, "sealed combined CBF/LUMA8 control differs")
    baseline = json.loads(BASE.read_text())
    sign.require(baseline["paired_control_sha256"] == PAIRED_SHA, "sealed combined deck uses different paired source ancestry")
    _, *native = native_inputs(args, CONTROL, CONTROL_SHA)
    args.output.mkdir(mode=0o700)
    paths = stage(args, baseline)
    if args.action == "lint":
        lint(args, paths)
    if args.action == "replay":
        replay(args, baseline, paths, *native)
    print(f"{args.action} accepted {len(paths)} sources in {args.output}", flush=True)
