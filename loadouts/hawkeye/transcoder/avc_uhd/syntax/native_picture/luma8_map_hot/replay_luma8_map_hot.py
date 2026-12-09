#!/usr/bin/env python3
"""Replay the exact I16-hot VCL4 with a 24-entry local LUMA8 SIG/LAST mirror."""

import json
import sys

from stage_luma8_map_hot import ENTROPY, HERE, overlay


LEVEL_HOT = HERE.parent / "level_hot"
CONTROL = LEVEL_HOT / "sony-au0-i16-level-hot-vcl4.json"
CONTROL_SHA = "0522cc945571ba35008c56c1cb11e5000506ad6dd4a0d6472da15e37ab02d2b9"
sys.path.insert(0, str(LEVEL_HOT))
from replay_level_hot import build_or_reuse, locate_sources, native_inputs, parse_replay_args, sign, verify_native


def sources(args, baseline, stage):
    files = locate_sources(args, baseline)
    for name, body in stage(files[ENTROPY].read_bytes()).items():
        path = args.output / name
        path.write_bytes(body)
        files[name] = path
    return files


def run_context_mirror(description, stage, baseline_path, baseline_sha, tag, keys, entries, extra_checks=None):
    args = parse_replay_args(description)
    baseline, vectors, vcl, control, profile, strip, free = native_inputs(args, baseline_path, baseline_sha)
    args.output.mkdir(mode=0o700)
    model, compiled, memory, resources = build_or_reuse(args, sources(args, baseline["source_sha256"], stage))
    data = sign.replay(args.output, model, vectors, vcl, control, profile, strip)
    terminal = verify_native(data, baseline, vcl)
    issue_log = args.output / "residual-issue-monitor.log"
    buckets, raw = sign.part(data["slice_cycles"], issue_log)
    delta = {name: baseline["bridge_cycle_partition"][name] - value for name, value in buckets.items()}
    classes, bypass_terminal = sign.read_classes(args.output / "lookup-classes.log")
    old_classes = baseline["residual_lookup_classes"]
    mirror_log = args.output / f"{tag}-hot.log"
    mirror = sign.counters(mirror_log, ("read_requests", "warm_hits", "cold_misses", "mirror_forwards",
                                        "same_edge_commands", "fallback_lookups", "blocked_commands", "seen_indices"))
    original_lookups = sum(old_classes[name]["lookups"] for name in keys)
    actual_lookups = sum(classes[name]["lookups"] for name in keys)
    sign.require(mirror["read_requests"] == sum(old_classes[name]["decision_requests"] for name in keys) ==
                 mirror["warm_hits"] + mirror["cold_misses"] and mirror["seen_indices"] == entries and
                 mirror["fallback_lookups"] == actual_lookups <= mirror["cold_misses"] and
                 mirror["mirror_forwards"] + actual_lookups == original_lookups and
                 all(old_classes[name]["same_edge_requests"] == classes[name]["same_edge_requests"]
                     and old_classes[name]["decision_requests"] == classes[name]["decision_requests"] for name in classes) and
                 all(new["lookups"] == old_classes[name]["lookups"] for name, new in classes.items() if name not in keys) and
                 sum(row["lookups"] for row in classes.values()) == raw["lookup_cycles"],
                 f"{tag} mirror lookup, branch or unaffected-worker accounting differs")
    mirror["cold_hits_forwarded_by_current_writeback"] = mirror["cold_misses"] - actual_lookups
    measured = baseline["slice_cycles"] - data["slice_cycles"]
    sign.require(sum(delta.values()) == measured and measured > 0, f"{tag} context mirror saved no modeled cycles")
    key = tag.replace("-", "_")
    result = {"schema": f"hawkeye-sony-au0-{tag}-hot-vcl4-v1", "physical": False, "native_au": 0, "native_vcl": 4,
              "gap_cycles": sign.GAP, "control_receipt_sha256": baseline_sha, "native_vectors_sha256": sign.digest(vectors),
              "model_lint_config_sha256": sign.NATIVE_LINT_SHA, "source_sha256": compiled, "original_positive_terminate": terminal,
              "baseline_slice_cycles": baseline["slice_cycles"], "cycles_saved": measured,
              "remaining_cycles_to_32_hz_slot": data["slice_cycles"] - sign.BUDGET, f"{key}_context_mirror": mirror,
              "state_valid_bits": entries * 8, "bridge_cycle_partition": buckets, "bridge_cycle_savings": delta,
              "bypass_responses_without_replacement": bypass_terminal, "residual_lookup_classes": classes,
              "bridge_issue_log_sha256": sign.digest(issue_log), f"{key}_hot_log_sha256": sign.digest(mirror_log),
              "build_mem_available_before_compile_kib": memory,
              "build_disk_free_before_compile_bytes": free if args.reuse_linked is None else None,
              "build_resources": resources, "reused_linked_model": args.reuse_linked is not None,
              **{key: value for key, value in data.items() if key != "cycles_saved"}}
    if extra_checks is not None:
        result.update(extra_checks(args.output, buckets))
    (args.output / f"sony-au0-{tag}-hot-vcl4.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"VCL4 {data['slice_cycles']:,} clocks, saved {measured:,}; {tag} mirror {mirror}; bridge edge savings {delta}", flush=True)


def run_mirror(description, stage, baseline_path, baseline_sha, family, entries):
    run_context_mirror(description, stage, baseline_path, baseline_sha, f"{family}-map", (f"{family}_sig", f"{family}_last"), entries)


if __name__ == "__main__":
    run_mirror(__doc__, overlay, CONTROL, CONTROL_SHA, "luma8", 24)
