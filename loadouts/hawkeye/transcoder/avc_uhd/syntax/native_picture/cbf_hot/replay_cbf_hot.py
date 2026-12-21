#!/usr/bin/env python3
"""Stage, lint or measure the CBF-only spatial overlay over native paired Sony VCL4."""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys

from stage_cbf_hot import ENTROPY, HERE, replacements

sys.path.insert(0, str(HERE.parent / "header_lookahead"))
from replay_header_lookahead import CONTROL, CONTROL_SHA, QUEUE, build_or_reuse, lint, locate_sources, native_inputs
from replay_header_lookahead import no_offer_checks, overlap, sign, verify_native


BASE = HERE.parent / "header_lookahead/sony-au0-header-lookahead-i16-pair-vcl4.json"
BASE_SHA = "f77937fbb5dd1eedb4a8ad0a7c06ef7ffa6ade8f262e49aad466d8c4664e0362"
FAMILIES = ("i16_cbf", "chroma_cbf")
COUNTS = ("requests", "mirror_hits", "same_edge_write_forwards", "registered_lookups", "hot_forwards", "hot_issues", "seen_indices")


def stage(args, baseline):
    paths = locate_sources(args, baseline["source_sha256"])
    for name, payload in replacements(paths[ENTROPY].read_bytes()).items():
        path = args.output / name
        path.write_bytes(payload)
        paths[name] = path
    manifest = {"paired_control_sha256": BASE_SHA, "sha256": {name: sign.digest(path) for name, path in paths.items()}}
    (args.output / "source-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return paths


def read_counters(path):
    rows = [list(map(int, line.split())) for line in path.read_text().splitlines()]
    sign.require([row[0] for row in rows] == [0, 1], "CBF family monitor did not record both banks")
    return {family: dict(zip(COUNTS, row[1:], strict=True)) for family, row in zip(FAMILIES, rows, strict=True)}


def replay(args, baseline, paths, vectors, vcl, control, profile, stock, free):
    model, compiled, memory, resources = build_or_reuse(args, paths)
    data = sign.replay(args.output, model, vectors, vcl, control, profile, stock)
    terminal = verify_native(data, baseline, vcl)
    counts, phases = overlap(args.output / "header-lookahead.log")
    queue = sign.counters(args.output / "chroma-elastic.log", QUEUE)
    pairs, pair_writes = map(int, (args.output / "i16-pair.log").read_text().split())
    sign.require(pairs == pair_writes == baseline["i16_normalized_pair"]["issued_and_retired"] and
                 all(value == data["matching_macroblocks"] for value in list(counts.values())[:5]) and
                 queue["accepted_blocks"] == queue["retired_blocks"] == data["matching_macroblocks"] * 10,
                 "CBF mirror changed paired commits, header ownership or chroma retirements")
    buckets, raw = sign.part(data["slice_cycles"], args.output / "residual-issue-monitor.log")
    classes, terminal_bypass = sign.read_classes(args.output / "lookup-classes.log")
    baseline_classes = baseline["residual_lookup_classes"]
    cbf = read_counters(args.output / "cbf-hot.log")
    sign.require(sum(row["lookups"] for row in classes.values()) == raw["lookup_cycles"] and
                 all(row["decision_requests"] == baseline_classes[name]["decision_requests"] for name, row in classes.items()) and
                 all(row["lookups"] == baseline_classes[name]["lookups"] for name, row in classes.items() if name not in FAMILIES),
                 "CBF mirror affected an independent context class")
    for name, bank in cbf.items():
        sign.require(bank["requests"] == classes[name]["decision_requests"] and
                     bank["registered_lookups"] == classes[name]["lookups"] == bank["seen_indices"] and
                     0 < bank["seen_indices"] <= 8 and 0 < bank["hot_issues"] <= bank["hot_forwards"] <= bank["mirror_hits"],
                     f"{name} did not preserve cold initialization and issue warm commands")
        bank["registered_lookups_saved"] = baseline_classes[name]["lookups"] - classes[name]["lookups"]
    saved = baseline["slice_cycles"] - data["slice_cycles"]
    delta = {name: baseline["bridge_cycle_partition"][name] - value for name, value in buckets.items()}
    sign.require(sum(delta.values()) == saved and delta["registered_context_reads"] ==
                 sum(bank["registered_lookups_saved"] for bank in cbf.values()), "native CBF cycle accounting does not balance")
    result = {**data, "schema": "hawkeye-sony-au0-vcl4-cbf-hot-v1", "physical": False,
              "native_au": 0, "native_vcl": 4, "gap_cycles": sign.GAP, "paired_control_sha256": BASE_SHA,
              "source_sha256": compiled, "source_vectors_sha256": sign.digest(vectors),
              "original_positive_terminate": terminal, "phase_cycles": phases, "lookahead": counts, "queue": queue,
              "i16_normalized_pairs": pairs, "cbf": cbf, "local_context_and_valid_bits": 128,
              "baseline_slice_cycles": baseline["slice_cycles"], "cycles_saved": saved,
              "remaining_cycles_to_32_hz_slot": data["slice_cycles"] - sign.BUDGET,
              "bridge_cycle_partition": buckets, "bridge_cycle_savings": delta,
              "residual_lookup_classes": classes, "bypass_responses_without_replacement": terminal_bypass,
              "build_mem_available_before_compile_kib": memory, "disk_free_at_admission_bytes": free,
              "build_resources": resources, **no_offer_checks(args.output, buckets)}
    (args.output / "sony-au0-cbf-hot-vcl4.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"VCL4 {data['slice_cycles']:,} clocks, saved {saved:,} versus I16 pair; {cbf}", flush=True)


def main():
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
    sign.require(sign.digest(BASE) == BASE_SHA, "sealed paired CBF control differs")
    baseline = json.loads(BASE.read_text())
    _, *native = native_inputs(args, CONTROL, CONTROL_SHA)
    args.output.mkdir(mode=0o700)
    paths = stage(args, baseline)
    if args.action == "lint":
        lint(args, paths)
    if args.action == "replay":
        replay(args, baseline, paths, *native)
    print(f"{args.action} accepted {len(paths)} exact HDL and replay sources in {args.output}", flush=True)


if __name__ == "__main__":
    main()
