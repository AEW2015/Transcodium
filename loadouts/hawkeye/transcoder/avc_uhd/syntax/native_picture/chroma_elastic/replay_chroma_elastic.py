#!/usr/bin/env python3
"""Replay native Sony VCL4 with a tagged two-entry chroma coefficient queue."""

import json
import sys

from stage_chroma_elastic import CHECKS, HERE, MONITOR, QUEUE, TOP, change, overlay


BASE = HERE.parent / "luma8_level_hot"
CONTROL = BASE / "sony-au0-luma8-level-hot-vcl4.json"
CONTROL_SHA = "28621e0e961f2dbf9f91b96ce0ecc46f77aefbfbc44d0acffb5023589605545d"
sys.path[:0] = [str(BASE), str(HERE.parent / "level_hot")]
from replay_level_hot import build_or_reuse, locate_sources, native_inputs, parse_replay_args, sign, verify_native
from replay_luma8_level_hot import no_offer_checks


def stage(args, baseline):
    files = locate_sources(args, baseline)
    monitor = change(files[MONITOR].read_text(), ".recon_ready(block_ready)", ".recon_ready(entropy_coefficient_credit)")
    for name, body in ((TOP, overlay(files[TOP].read_bytes())), (MONITOR, monitor.encode())):
        path = args.output / name
        path.write_bytes(body)
        files[name] = path
    files[QUEUE.name] = QUEUE
    files[CHECKS.name] = CHECKS
    return files


def main():
    args = parse_replay_args(__doc__)
    baseline, vectors, vcl, control, profile, strip, free = native_inputs(args, CONTROL, CONTROL_SHA)
    args.output.mkdir(mode=0o700)
    model, compiled, memory, resources = build_or_reuse(args, stage(args, baseline["source_sha256"]))
    data = sign.replay(args.output, model, vectors, vcl, control, profile, strip)
    directed = next(line for line in (args.output / "model.log").read_text().splitlines()
                    if line.startswith("CHROMA_ELASTIC_DIRECTED_PASS "))
    terminal = verify_native(data, baseline, vcl)
    issue_log = args.output / "residual-issue-monitor.log"
    buckets, raw = sign.part(data["slice_cycles"], issue_log)
    delta = {name: baseline["bridge_cycle_partition"][name] - value for name, value in buckets.items()}
    classes, bypass_terminal = sign.read_classes(args.output / "lookup-classes.log")
    class_control = baseline["residual_lookup_classes"]
    monitor = args.output / "chroma-elastic.log"
    queue = sign.counters(monitor, ("accepted_blocks", "retired_blocks", "empty_bypass_blocks", "full_retire_and_refill",
                                    "accepted_before_reconstruction_ready", "scheduled_input_held_by_full_queue",
                                    "empty_cycles", "one_entry_cycles", "two_entry_cycles"))
    sign.require(queue["accepted_blocks"] == queue["retired_blocks"] == data["matching_macroblocks"] * 10 and
                 queue["accepted_before_reconstruction_ready"] > 0 and queue["full_retire_and_refill"] > 0 and
                 sum(row["lookups"] for row in classes.values()) == raw["lookup_cycles"] and
                 all(new["decision_requests"] == class_control[name]["decision_requests"] for name, new in classes.items()),
                 "chroma queue missed a native retirement, early accept or exact arithmetic command")
    measured = baseline["slice_cycles"] - data["slice_cycles"]
    sign.require(sum(delta.values()) == measured, "chroma elastic cycle accounting differs")
    result = {"schema": "hawkeye-sony-au0-chroma-elastic-vcl4-v1", "physical": False, "native_au": 0, "native_vcl": 4,
              "gap_cycles": sign.GAP, "control_receipt_sha256": CONTROL_SHA, "native_vectors_sha256": sign.digest(vectors),
              "model_lint_config_sha256": sign.NATIVE_LINT_SHA, "source_sha256": compiled, "original_positive_terminate": terminal,
              "directed_checks": directed, "baseline_slice_cycles": baseline["slice_cycles"], "cycles_saved": measured,
              "remaining_cycles_to_32_hz_slot": data["slice_cycles"] - sign.BUDGET, "queue": queue,
              "queue_payload_bits": 560, "bridge_cycle_partition": buckets, "bridge_cycle_savings": delta,
              "residual_lookup_classes": classes, "bypass_responses_without_replacement": bypass_terminal,
              "bridge_issue_log_sha256": sign.digest(issue_log), "chroma_elastic_log_sha256": sign.digest(monitor),
              "build_mem_available_before_compile_kib": memory,
              "build_disk_free_before_compile_bytes": free if args.reuse_linked is None else None,
              "build_resources": resources, "reused_linked_model": args.reuse_linked is not None,
              **{key: value for key, value in data.items() if key != "cycles_saved"}, **no_offer_checks(args.output, buckets)}
    (args.output / "sony-au0-chroma-elastic-vcl4.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"VCL4 {data['slice_cycles']:,} clocks, saved {measured:,}; chroma queue {queue}; bridge savings {delta}", flush=True)


if __name__ == "__main__":
    main()
