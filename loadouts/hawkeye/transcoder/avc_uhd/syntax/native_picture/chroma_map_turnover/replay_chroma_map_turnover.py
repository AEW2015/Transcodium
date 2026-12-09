#!/usr/bin/env python3
"""Replay native Sony VCL4 with single-bin chroma map successor turnover."""

import json
import sys

from stage_chroma_map_turnover import HERE, WORKER, overlay


CONTROL = HERE.parent / "chroma_map_hot/sony-au0-chroma-map-hot-vcl4.json"
CONTROL_SHA = "c50bad98fec552bd83a44b4b413ef4278afa4237de1cce5cbbfd1d6e3f8c3d5e"
ISSUE = HERE.parent / "issue_schedule/sony-au0-vcl4-issue-schedule.json"
ISSUE_SHA = "f693bb1f639beee29241bc4cad7aa6ec386c4f6091b92b77e65a31c90853a14a"
CHECKS = HERE / "au0_chroma_turnover_checks.sv"
sys.path.insert(0, str(HERE.parent / "level_hot"))
from replay_level_hot import build_or_reuse, locate_sources, native_inputs, parse_replay_args, sign, verify_native


def stage(args, baseline):
    files = locate_sources(args, baseline)
    path = args.output / WORKER
    path.write_bytes(overlay(files[WORKER].read_bytes()))
    files[WORKER] = path
    files[CHECKS.name] = CHECKS
    return files


def main():
    args = parse_replay_args(__doc__)
    baseline, vectors, vcl, control, profile, strip, free = native_inputs(args, CONTROL, CONTROL_SHA)
    sign.require(sign.digest(ISSUE) == ISSUE_SHA, "original chroma source issue reference differs")
    trace = json.loads(ISSUE.read_text())["arithmetic_trace"]["adjacent_same_map_edges"]
    source_sig = sum(count for name, count in trace.items() if name.startswith("chroma_") and ":sig=" in name)
    source_last = sum(count for name, count in trace.items() if name.startswith("chroma_") and ":last=" in name)
    args.output.mkdir(mode=0o700)
    model, compiled, memory, resources = build_or_reuse(args, stage(args, baseline["source_sha256"]))
    data = sign.replay(args.output, model, vectors, vcl, control, profile, strip)
    directed = next(line for line in (args.output / "model.log").read_text().splitlines()
                    if line.startswith("CHROMA_MAP_TURNOVER_DIRECTED_PASS "))
    terminal = verify_native(data, baseline, vcl)
    issue_log = args.output / "residual-issue-monitor.log"
    buckets, raw = sign.part(data["slice_cycles"], issue_log)
    delta = {name: baseline["bridge_cycle_partition"][name] - value for name, value in buckets.items()}
    classes, bypass_terminal = sign.read_classes(args.output / "lookup-classes.log")
    old_classes = baseline["residual_lookup_classes"]
    targets = ("chroma_sig", "chroma_last")
    successors = sign.counters(args.output / "chroma-turnover.log", ("cbf_offers", "sig_offers", "last_offers", "cbf_accepts",
                                                                     "sig_accepts", "last_accepts", "direct_arithmetic"))
    sign.require(successors["sig_offers"] == source_sig and successors["last_offers"] == source_last and
                 successors["cbf_offers"] > 0 and
                 sum(successors[f"{kind}_accepts"] for kind in ("cbf", "sig", "last")) ==
                 sum(classes[name]["same_edge_requests"] for name in targets) and
                 sum(classes[name]["same_edge_issues"] for name in targets) == successors["direct_arithmetic"] and
                 all(old_classes[name]["lookups"] == new["lookups"] and
                     old_classes[name]["decision_requests"] == new["decision_requests"] for name, new in classes.items()) and
                 sum(row["lookups"] for row in classes.values()) == raw["lookup_cycles"],
                 "chroma handoff does not match source trace or held context accounting")
    measured = baseline["slice_cycles"] - data["slice_cycles"]
    sign.require(sum(delta.values()) == measured and measured > 0, "chroma map turnover saved no measured cycles")
    result = {"schema": "hawkeye-sony-au0-chroma-map-turnover-vcl4-v1", "physical": False, "native_au": 0, "native_vcl": 4,
              "gap_cycles": sign.GAP, "control_receipt_sha256": CONTROL_SHA, "issue_schedule_receipt_sha256": ISSUE_SHA,
              "native_vectors_sha256": sign.digest(vectors), "model_lint_config_sha256": sign.NATIVE_LINT_SHA,
              "source_sha256": compiled, "original_positive_terminate": terminal, "directed_checks": directed,
              "baseline_slice_cycles": baseline["slice_cycles"], "cycles_saved": measured,
              "remaining_cycles_to_32_hz_slot": data["slice_cycles"] - sign.BUDGET, "chroma_successors": successors,
              "source_same_map_successors": {"sig": source_sig, "last": source_last},
              "bridge_cycle_partition": buckets, "bridge_cycle_savings": delta, "residual_lookup_classes": classes,
              "bypass_responses_without_replacement": bypass_terminal, "bridge_issue_log_sha256": sign.digest(issue_log),
              "build_mem_available_before_compile_kib": memory,
              "build_disk_free_before_compile_bytes": free if args.reuse_linked is None else None,
              "build_resources": resources, "reused_linked_model": args.reuse_linked is not None,
              **{key: value for key, value in data.items() if key != "cycles_saved"}}
    (args.output / "sony-au0-chroma-map-turnover-vcl4.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"VCL4 {data['slice_cycles']:,} clocks, saved {measured:,}; chroma successors {successors}; bridge savings {delta}", flush=True)


if __name__ == "__main__":
    main()
