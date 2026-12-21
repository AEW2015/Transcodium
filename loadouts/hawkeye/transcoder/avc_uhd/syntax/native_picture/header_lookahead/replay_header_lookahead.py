#!/usr/bin/env python3
"""Stage, lint or replay the stalled original Sony VCL4 with tagged header lookahead."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import subprocess
import sys

from stage_header_lookahead import ENTROPY, HERE, TOP, overlay
from stage_late_fault import apply_guard

sys.path[:0] = [str(HERE.parent / name) for name in ("luma8_level_hot", "level_hot")]
sys.path.insert(0, str(HERE.parent / "issue_schedule/mps_pair"))
from replay_level_hot import build_or_reuse, locate_sources, native_inputs, sign, verify_native
from replay_luma8_level_hot import no_offer_checks
from stage_i16_pair_normalized import replacements as pair_replacements


CONTROL = HERE.parent / "chroma_elastic/sony-au0-chroma-elastic-vcl4.json"
CONTROL_SHA = "f265f5a50ebda627ed16f8c49d6f426c4cca2cff5b816e31aab0fb62bacee5c8"
LOOKAHEAD = HERE / "sony-au0-header-lookahead-vcl4.json"
LOOKAHEAD_SHA = "59e356953aa64ce73f1d74440d9e8348b9b122af11ac74815bc1aba19e6cbbef"
PHASES = ("idle", "init", "type", "prediction", "qp", "header", "residual", "terminate_command",
          "terminate_response", "next_type", "drain", "done")
COUNTERS = ("syntax_claims", "pixel_requests", "pixel_responses", "admitted_headers", "entropy_commits",
            "syntax_cycles_before_pixel_grant", "syntax_commands_before_pixel_grant", "formed_header_waiting_pixel",
            "syntax_cycles_before_preceding_pixel_retire", "syntax_commands_before_preceding_pixel_retire")
QUEUE = ("accepted_blocks", "retired_blocks", "empty_bypass_blocks", "full_retire_and_refill",
         "accepted_before_reconstruction_ready", "scheduled_input_held_by_full_queue",
         "empty_cycles", "one_entry_cycles", "two_entry_cycles")


def make_stage(args, baseline):
    paths = locate_sources(args, baseline["source_sha256"])
    replacements = overlay(paths[TOP].read_bytes(), paths[ENTROPY].read_bytes(), not args.disabled)
    if args.guard_late_fault:
        replacements = apply_guard(replacements, not args.disabled)
    if args.i16_pair:
        originals = {name: replacements.get(name, path.read_bytes()) for name, path in paths.items()}
        replacements.update(pair_replacements(originals))
    for name, payload in replacements.items():
        path = args.output / name
        path.write_bytes(payload)
        paths[name] = path
    files = {name: sign.digest(path) for name, path in paths.items()}
    manifest = {"control_sha256": CONTROL_SHA, "enabled": not args.disabled, "sha256": files}
    if args.guard_late_fault:
        manifest["late_fault_guard"] = True
    if args.i16_pair:
        manifest["i16_normalized_pair"] = True
    (args.output / "source-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return paths


def lint(args, paths):
    helper = run_path(str(sign.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = helper["resolve_tool"](args.verilator)
    config = args.native / "lint.vlt"
    sources = [path for path in paths.values() if path.suffix == ".sv"]
    with (args.output / "lint.log").open("xb") as log:
        subprocess.run([verilator, "--lint-only", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1", "--top-module",
                        TOP.removesuffix(".sv"), f"-I{sign.AVC / 'cabac'}", config, *sources], stdout=log,
                       stderr=subprocess.STDOUT, env=helper["verilator_environment"](verilator), check=True, timeout=60)


def overlap(path):
    counts, *phase_rows = [list(map(int, row.split())) for row in path.read_text().splitlines()]
    sign.require([row[0] for row in phase_rows] == list(range(len(PHASES))), "native header phase log is malformed")
    return dict(zip(COUNTERS, counts, strict=True)), dict(zip(PHASES, (row[1] for row in phase_rows), strict=True))


def replay(args, baseline, paths, vectors, vcl, control, profile, stock, free):
    model, compiled, memory, resources = build_or_reuse(args, paths)
    data = sign.replay(args.output, model, vectors, vcl, control, profile, stock)
    terminal = verify_native(data, baseline, vcl)
    counts, phases = overlap(args.output / "header-lookahead.log")
    macroblocks = data["matching_macroblocks"]
    sign.require(counts["admitted_headers"] == counts["entropy_commits"] == macroblocks,
                 "admitted headers or successful entropy commits differ from the original slice")
    if args.disabled:
        sign.require(data["slice_cycles"] == baseline["slice_cycles"] and counts["syntax_claims"] == 0 and
                     counts["syntax_commands_before_pixel_grant"] == 0, "disabled lookahead changed baseline behavior")
    else:
        sign.require(all(counts[name] == macroblocks for name in COUNTERS[:5]) and
                     counts["syntax_commands_before_pixel_grant"] > 0, "native header lookahead did no work ahead of pixel grants")
    queue = sign.counters(args.output / "chroma-elastic.log", QUEUE)
    sign.require(queue["accepted_blocks"] == queue["retired_blocks"] == macroblocks * 10,
                 "original chroma owner did not drain all once-accepted blocks")
    buckets, raw = sign.part(data["slice_cycles"], args.output / "residual-issue-monitor.log")
    classes, terminal_bypass = sign.read_classes(args.output / "lookup-classes.log")
    pairs = 0
    if args.i16_pair:
        pairs, writes = map(int, (args.output / "i16-pair.log").read_text().split())
        sign.require(0 < pairs == writes <= 88723, "native normalized pair count or exact retirements differ")
    sign.require(sum(row["lookups"] for row in classes.values()) == raw["lookup_cycles"] and
                 all(row["decision_requests"] + (pairs if name == "i16_last" else 0) ==
                     baseline["residual_lookup_classes"][name]["decision_requests"]
                     for name, row in classes.items()), "header lookahead changed residual decisions or lookup accounting")
    result = {**data, "schema": "hawkeye-sony-au0-vcl4-header-lookahead-v1", "physical": False,
              "native_au": 0, "native_vcl": 4, "gap_cycles": sign.GAP, "enabled": not args.disabled,
              "control_sha256": CONTROL_SHA, "source_sha256": compiled, "source_vectors_sha256": sign.digest(vectors),
              "original_positive_terminate": terminal, "phase_cycles": phases, "lookahead": counts, "queue": queue,
              "baseline_slice_cycles": baseline["slice_cycles"], "cycles_saved": baseline["slice_cycles"] - data["slice_cycles"],
              "remaining_cycles_to_32_hz_slot": data["slice_cycles"] - sign.BUDGET,
              "bridge_cycle_partition": buckets, "residual_lookup_classes": classes,
              "bypass_responses_without_replacement": terminal_bypass,
              "build_mem_available_before_compile_kib": memory, "disk_free_at_admission_bytes": free,
              "build_resources": resources, **no_offer_checks(args.output, buckets)}
    if args.guard_late_fault:
        result["late_fault_guard"] = True
    if args.i16_pair:
        sign.require(sign.digest(LOOKAHEAD) == LOOKAHEAD_SHA, "paired native comparison requires the sealed lookahead receipt")
        lookahead = json.loads(LOOKAHEAD.read_text())
        result["i16_normalized_pair"] = {"issued_and_retired": pairs, "lookahead_control_sha256": LOOKAHEAD_SHA,
                                         "cycles_saved_after_lookahead": lookahead["slice_cycles"] - data["slice_cycles"],
                                         "partition_savings_after_lookahead": {name: lookahead["bridge_cycle_partition"][name] - value
                                                                               for name, value in buckets.items()}}
    (args.output / "sony-au0-header-lookahead-vcl4.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"VCL4 {data['slice_cycles']:,} clocks, saved {result['cycles_saved']:,} versus chroma elastic; {counts}", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--sources", nargs="+", type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--action", choices=("stage", "lint", "replay"), default="stage")
    parser.add_argument("--disabled", action="store_true")
    parser.add_argument("--guard-late-fault", action="store_true")
    parser.add_argument("--i16-pair", action="store_true")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--reserve-available-gib", type=float, default=12)
    parser.add_argument("--min-disk-gib", type=float, default=8)
    parser.add_argument("--reuse-linked", type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    if args.i16_pair and (not args.guard_late_fault or args.disabled):
        parser.error("--i16-pair needs enabled lookahead with --guard-late-fault")
    baseline, *native = native_inputs(args, CONTROL, CONTROL_SHA)
    args.output.mkdir(mode=0o700)
    paths = make_stage(args, baseline)
    if args.action == "lint":
        lint(args, paths)
    if args.action == "replay":
        replay(args, baseline, paths, *native)
    print(f"{args.action} accepted {len(paths)} exact HDL and replay sources in {args.output}", flush=True)


if __name__ == "__main__":
    main()
