#!/usr/bin/env python3
"""Stage or replay the original paired Sony VCL4 with LUMA8 SIGN turnover."""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys

from stage_luma8_sign_first import BASE, HERE, digest, sources


sys.path[:0] = [str(HERE.parent / name) for name in ("header_lookahead", "cbf_hot", "issue_schedule")]
from profile_vcl4_issue import IssueTrace, replay as source_replay
from replay_cbf_hot import read_counters as read_cbf_counters
from replay_header_lookahead import CONTROL, CONTROL_SHA, QUEUE, build_or_reuse, lint, locate_sources, native_inputs
from replay_header_lookahead import no_offer_checks, overlap, sign, verify_native
from stage_cbf_hot import ENTROPY, compose_disjoint


BASE_SHA = "f77937fbb5dd1eedb4a8ad0a7c06ef7ffa6ade8f262e49aad466d8c4664e0362"
DIRECTED = HERE / "sony-au0-luma8-sign-first-directed.json"
CBF_CONTROL = HERE.parent / "cbf_hot/sony-au0-cbf-hot-vcl4.json"
CBF_CONTROL_SHA = "985b241b02a8baed284bdd3dba462ba61f4fd444f85ed8ac6bd5a7b930a9922b"
MONITOR = HERE / "au0_luma8_sign_first_monitor.sv"
COUNTERS = ("offers", "accepted", "direct_arithmetic_commands", "authoritative_context_checks",
            "same_index_forward_checks", "luma8_decision_trace_rows")


class LevelTrace(IssueTrace):
    def __init__(self, arithmetic, stream):
        super().__init__(arithmetic)
        self.stream = stream
        self.in_level_block = False
        self.firsts = 0
        self.continuations = 0

    def append(self, event):
        if event[1] == self.decision and 426 <= self.context <= 435:
            print(self.context, event[4], event[6], event[7], event[-3], event[-2], event[-1] % 65536, file=self.stream)
            if self.context <= 430:
                self.firsts += 1
                self.continuations += int(self.in_level_block)
                self.in_level_block = True
        elif event[1] in (self.decision, self.terminate):
            self.in_level_block = False
        super().append(event)

    def result(self):
        return {**super().result(), "luma8_firsts": self.firsts, "luma8_continuations": self.continuations}


def stage(args, baseline):
    paths = locate_sources(args, baseline["source_sha256"])
    changed = sources()
    tested = json.loads(DIRECTED.read_bytes())
    sign.require(all(tested["source_sha256"][name] == digest(data) for name, data in changed.items()),
                 "joined LUMA8 RTL differs from the exact directed proof")
    if args.with_cbf:
        changed = compose_disjoint(paths[ENTROPY].read_bytes(), changed)
    for name, data in changed.items():
        path = args.output / name
        path.write_bytes(data)
        paths[name] = path
    paths[MONITOR.name] = MONITOR
    manifest = {"paired_control_sha256": BASE_SHA, "with_cbf": args.with_cbf,
                "sha256": {name: sign.digest(path) for name, path in paths.items()}}
    (args.output / "source-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return paths


def compare_trace(args, vectors):
    expected = args.output / "luma8-decision-source.log"
    with expected.open("x") as stream:
        trace = source_replay(vectors, args.oracle / "src", trace_factory=lambda ops: LevelTrace(ops, stream))
    actual = args.output / "luma8-decision-trace.log"
    sign.require(trace["matched_macroblock_boundaries"] == 4080 and sign.digest(actual) == sign.digest(expected),
                 "exact LUMA8 context/decision/transition/arithmetic trace differs from the Sony input")
    return sign.digest(actual), trace["luma8_firsts"], trace["luma8_continuations"]


def verify_composed_cbf(output, result):
    sign.require(sign.digest(CBF_CONTROL) == CBF_CONTROL_SHA, "sealed CBF-only control differs")
    control = json.loads(CBF_CONTROL.read_bytes())
    monitor = read_cbf_counters(output / "cbf-hot.log")
    sources = {ENTROPY, "avc_sony_cbf_hot_context.sv", "au0_cbf_hot_monitor.sv"}
    sign.require(control["paired_control_sha256"] == result["paired_control_sha256"] and
                 all(result["source_sha256"][name] == control["source_sha256"][name] for name in sources),
                 "composed CBF sources differ from the CBF-only RTL proof")
    for name, bank in monitor.items():
        expected = control["cbf"][name]
        sign.require(all(expected[key] == count for key, count in bank.items()) and
                     result["residual_lookup_classes"][name] == control["residual_lookup_classes"][name],
                     f"composed {name} changed CBF-only mirror coverage")
        bank["registered_lookups_saved"] = expected["registered_lookups_saved"]
    sign.require(sum(bank["registered_lookups_saved"] for bank in monitor.values()) ==
                 result["bridge_cycle_savings"]["registered_context_reads"],
                 "composed CBF lookup savings do not match the bridge partition")
    return {"cbf_control_sha256": CBF_CONTROL_SHA, "cbf": monitor,
            "cbf_only_slice_cycles": control["slice_cycles"]}


def replay(args, baseline, paths, vectors, vcl, control, profile, stock, free):
    model, compiled, memory, resources = build_or_reuse(args, paths)
    data = sign.replay(args.output, model, vectors, vcl, control, profile, stock)
    terminal = verify_native(data, baseline, vcl)
    counts, phases = overlap(args.output / "header-lookahead.log")
    queue = sign.counters(args.output / "chroma-elastic.log", QUEUE)
    pairs, writes = map(int, (args.output / "i16-pair.log").read_text().split())
    matched = data["matching_macroblocks"]
    sign.require(pairs == writes == baseline["i16_normalized_pair"]["issued_and_retired"] and
                 all(value == matched for value in list(counts.values())[:5]) and
                 queue["accepted_blocks"] == queue["retired_blocks"] == matched * 10,
                 "LUMA8 turnover changed paired commits, syntax ownership or planar retirements")
    buckets, raw = sign.part(data["slice_cycles"], args.output / "residual-issue-monitor.log")
    classes, _ = sign.read_classes(args.output / "lookup-classes.log")
    observations = sign.counters(args.output / "luma8-sign-first.log", COUNTERS)
    no_offer = no_offer_checks(args.output, buckets)
    trace_sha, firsts, continuations = compare_trace(args, vectors)
    sign.require(sum(row["lookups"] for row in classes.values()) == raw["lookup_cycles"] and
                 all(row["decision_requests"] == baseline["residual_lookup_classes"][name]["decision_requests"]
                     for name, row in classes.items()), "joined LUMA8 logic changed decision or lookup accounting")
    sign.require(observations["luma8_decision_trace_rows"] == classes["luma8_levels"]["decision_requests"] and
                 observations["offers"] == observations["accepted"] == continuations and continuations < firsts and
                 observations["direct_arithmetic_commands"] > 0 and observations["same_index_forward_checks"] > 0,
                 "original LUMA8 successor or real repeated-context coverage differs")
    saved = baseline["slice_cycles"] - data["slice_cycles"]
    savings = {name: baseline["bridge_cycle_partition"][name] - value for name, value in buckets.items()}
    sign.require(saved > 0 and sum(savings.values()) == saved, "joined LUMA8 cycle accounting does not balance")
    scope = "Original Sony AU0 VCL4 with LUMA8 SIGN-to-FIRST turnover"
    if args.with_cbf:
        scope += " and local CBF mirrors"
    result = {**data, "scope": scope,
              "physical": False, "with_cbf": args.with_cbf, "paired_control_sha256": BASE_SHA,
              "source_sha256": compiled, "source_vectors_sha256": sign.digest(vectors),
              "original_positive_terminate": terminal, "luma8_decision_trace_sha256": trace_sha,
              "luma8_source_first_bins": firsts, "luma8_source_continuations": continuations,
              "lookahead": counts, "phase_cycles": phases, "queue": queue, "i16_normalized_pairs": pairs,
              "luma8_sign_successors": observations, "baseline_slice_cycles": baseline["slice_cycles"],
              "cycles_saved": saved, "remaining_cycles_to_32_hz_slot": data["slice_cycles"] - sign.BUDGET,
              "bridge_cycle_partition": buckets, "bridge_cycle_savings": savings,
              "residual_lookup_classes": classes, "build_resources": resources,
              "build_mem_available_before_compile_kib": memory, "disk_free_at_admission_bytes": free, **no_offer}
    if args.with_cbf:
        result.update(verify_composed_cbf(args.output, result))
    (args.output / "sony-au0-luma8-sign-first-vcl4.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"VCL4 {data['slice_cycles']:,} clocks, saved {saved:,}; {observations}", flush=True)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--sources", nargs="+", type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--with-cbf", action="store_true")
    parser.add_argument("--action", choices=("stage", "lint", "replay"), default="stage")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--reserve-available-gib", type=float, default=12)
    parser.add_argument("--min-disk-gib", type=float, default=8)
    parser.add_argument("--reuse-linked", type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    sign.require(sign.digest(BASE) == BASE_SHA, "sealed paired control differs")
    baseline = json.loads(BASE.read_text())
    _, *native = native_inputs(args, CONTROL, CONTROL_SHA)
    args.output.mkdir(mode=0o700)
    paths = stage(args, baseline)
    if args.action == "lint":
        lint(args, paths)
    if args.action == "replay":
        replay(args, baseline, paths, *native)
    print(f"{args.action} accepted {len(paths)} source files at {args.output}", flush=True)
