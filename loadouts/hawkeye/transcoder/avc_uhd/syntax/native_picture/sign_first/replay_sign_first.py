#!/usr/bin/env python3
"""Replay the full original VCL4 on the pinned LUMA8 deck with I16 SIGN turnover."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
import shutil
import sys

from stage_sign_first import CHAIN_LEVEL, HERE, PINS, sources


NATIVE_PICTURE = HERE.parent
AVC = HERE.parents[2]
BASE = NATIVE_PICTURE / "luma8_map_turnover/sony-au0-luma8-map-turnover-vcl4.json"
BASE_SHA = "33d11c01dfa13f6ebad27d7f87f71a94ed92e2030959529105dabe129d97cf8c"
ISSUE = NATIVE_PICTURE / "issue_schedule/sony-au0-vcl4-issue-schedule.json"
ISSUE_MONITOR = NATIVE_PICTURE / "context_handoff/au0_residual_issue_monitor.sv"
ISSUE_MONITOR_SHA = "16af2f2e75c0cf38ec9a8cc19cf1d6041cc7b5f18f099bbd3eaa8c14d4ca1f9d"
NATIVE_LINT_SHA = "e41e5e01091680be50440106bc6d40a6eaa53610c32112d209d8e944d37b3245"
DIRECTED = HERE / "sony-au0-i16-sign-first-directed.json"
TURNOVER_MONITOR = HERE / "au0_sign_first_monitor.sv"
sys.path[:0] = [str(NATIVE_PICTURE / folder) for folder in ("luma8_map_turnover", "window_renorm", "map_turnover")]
from replay_luma8_map_turnover import read_classes
from replay_map_turnover import compile_sources, counters
from replay_window_native import BUDGET, CONTROL, FIRST_MB, GAP, NATIVE, digest, replay, require


def exact_source_map(args, baseline, directed):
    overlay = sources()
    require({name: PINS[name] for name in overlay if name != CHAIN_LEVEL} == {
        name: baseline[name] for name in overlay if name != CHAIN_LEVEL}, "overlay owners do not match LUMA8 deck")
    files = {}
    for name, expected in baseline.items():
        candidates = (args.native / name, *(root / name for root in args.sources), *AVC.rglob(name))
        original = next((p for p in candidates if p.is_file() and digest(p) == expected), None)
        require(original is not None, f"cannot find exact LUMA8 VCL4 control source {name}")
        files[name] = original
    for name, body in overlay.items():
        path = args.output / name
        path.write_bytes(body)
        require(digest(path) == directed["candidate_source_sha256"][name], f"directed overlay differs for {name}")
        files[name] = path
    require(digest(ISSUE_MONITOR) == ISSUE_MONITOR_SHA and
            files["avc_i_row_cross_entropy.sv"].read_bytes().count(ISSUE_MONITOR.read_bytes()) == 1,
            "sealed LUMA8 deck must embed exactly the same bridge issue monitor")
    files[TURNOVER_MONITOR.name] = TURNOVER_MONITOR
    return files


def part(cycles, log):
    observed = {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", log.read_text())}
    edges = {"outside_residual": cycles - observed["cycles"], "residual_retire": observed["response_consumed"],
             "worker_no_offer": observed["worker_no_offer"], "no_same_edge_replacement": observed["requests"],
             "registered_context_reads": observed["lookup_cycles"], "cold_command_stage": observed["command_issued"],
             "late_response_edges": observed["response_not_ready"]}
    require(sum(edges.values()) == cycles, "residual issue phase counts do not balance")
    return edges, observed


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--sources", nargs="+", type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--reserve-available-gib", type=float, default=12)
    parser.add_argument("--min-disk-gib", type=float, default=8)
    args = parser.parse_args()
    baseline, directed, native, sealed, issue = (json.loads(path.read_text()) for path in (BASE, DIRECTED, NATIVE, CONTROL, ISSUE))
    require(digest(BASE) == BASE_SHA == issue["pinned_sha256"]["vcl4_rtl_receipt"] and
            digest(args.native / "lint.vlt") == NATIVE_LINT_SHA and
            digest(args.native / NATIVE.name) == digest(NATIVE) == sealed["fresh_native_proof_sha256"],
            "native or LUMA8 source ancestry differs")
    vectors = args.native / "private-picture-vectors.txt"
    require(digest(vectors) == sealed["native_vectors_sha256"] == issue["pinned_sha256"]["vectors"], "original vectors differ")
    stock_path = args.oracle / "stock.i420"
    require(digest(stock_path) == native["stock_i420_sha256"], "independent stock raster differs")
    stock = stock_path.read_bytes()
    case = next(o for o in sealed["observations"] if o["gap_cycles"] == GAP)
    vcl = next(s for s in native["native_slice_boundaries"] if s["first_mb"] == FIRST_MB)
    control = next(s for s in case["slices"] if s["first_mb"] == FIRST_MB)
    profile = next(s for s in case["profile_by_vcl"] if s["first_mb"] == FIRST_MB)
    full_y, first_y, strip_y = 3840 * 2160, FIRST_MB // 240 * 16 * 3840, vcl["macroblocks"] // 240 * 16 * 3840
    cb, cr, strip_c = full_y + first_y // 4, full_y + full_y // 4 + first_y // 4, strip_y // 4
    strip = stock[first_y:first_y + strip_y] + stock[cb:cb + strip_c] + stock[cr:cr + strip_c]
    del stock
    free = shutil.disk_usage(args.output.parent).free
    require(free >= args.min_disk_gib * 2**30, f"disk guard blocked build at {free / 2**30:.2f} GiB")
    args.output.mkdir(mode=0o700)
    model, compiled, memory, resources = compile_sources(args, exact_source_map(args, baseline["source_sha256"], directed))
    data = replay(args.output, model, vectors, vcl, control, profile, strip)
    exact = ("matching_macroblocks", "stock_i420_sha256", "stock_i420_bytes", "decision_commands",
             "bypass_commands", "terminate_commands", "cabac_bits_consumed")
    require(all(data[key] == baseline[key] for key in exact), "SIGN turnover changed native pixels or arithmetic trace")
    terminal = [vcl[key] for key in ("actual_end_mb", "ending_cabac_bits", "ending_range", "ending_offset", "picked_source_terminate_bin")]
    require(terminal == baseline["original_positive_terminate"], "sealed positive native VCL4 termination differs")
    monitor = args.output / "residual-issue-monitor.log"
    buckets, issue_raw = part(data["slice_cycles"], monitor)
    base_buckets = issue["budget"]["measured_disjoint_edge_partition"]
    delta = {name: base_buckets[name] - value for name, value in buckets.items()}
    signs = counters(args.output / "sign-first.log", ("dc_offers", "ac_offers", "dc_accepts", "ac_accepts", "direct_commands"))
    classes, bypass_terminal = read_classes(args.output / "lookup-classes.log")
    require(signs["dc_accepts"] > 0 and signs["ac_accepts"] > 0 and signs["dc_offers"] + signs["ac_offers"] ==
            issue["arithmetic_trace"]["sign_to_level_decision_edges"]["i16"], "native sign-to-level handoff count differs")
    require(sum(row["lookups"] for row in classes.values()) == issue_raw["lookup_cycles"], "lookup monitor imbalance")
    output = {"schema": "hawkeye-sony-au0-i16-sign-first-vcl4-v1", "physical": False, "native_au": 0, "native_vcl": 4,
              "gap_cycles": GAP, "control_receipt_sha256": digest(BASE), "directed_receipt_sha256": digest(DIRECTED),
              "issue_schedule_receipt_sha256": digest(ISSUE), "native_vectors_sha256": digest(vectors),
              "model_lint_config_sha256": NATIVE_LINT_SHA, "control_source_sha256": baseline["source_sha256"],
              "source_sha256": compiled, "original_positive_terminate": terminal, "sign_first": signs,
              "baseline_slice_cycles": baseline["slice_cycles"], "cycles_saved": baseline["slice_cycles"] - data["slice_cycles"],
              "remaining_cycles_to_32_hz_slot": data["slice_cycles"] - BUDGET, "bridge_cycle_partition": buckets,
              "bridge_cycle_savings": delta, "residual_issue_monitor_log_sha256": digest(monitor),
              "bypass_responses_without_replacement": bypass_terminal, "residual_lookup_classes": classes,
              "build_mem_available_before_compile_kib": memory, "build_disk_free_before_compile_bytes": free,
              "build_resources": resources, **{key: value for key, value in data.items() if key != "cycles_saved"}}
    (args.output / "sony-au0-i16-sign-first-vcl4.json").write_text(json.dumps(output, indent=2) + "\n")
    print(f"VCL4 {data['slice_cycles']:,} clocks, saved {output['cycles_saved']:,}; bridge edge savings {delta}", flush=True)


if __name__ == "__main__":
    main()
