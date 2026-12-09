#!/usr/bin/env python3
"""Replay the sealed SIGN-to-FIRST VCL4 with a 20-entry I16 level context mirror."""

from argparse import ArgumentParser
import json
from pathlib import Path
import shlex
import shutil
import sys

from stage_level_hot import ENTROPY, HERE, overlay


SIGN_FIRST = HERE.parent / "sign_first"
CONTROL = SIGN_FIRST / "sony-au0-i16-sign-first-vcl4.json"
CONTROL_SHA = "51bfd3d5f0610d56a57bcb28b31e8ded0b84663063fe92bcaf2805458a56f339"
MONITOR = HERE / "au0_level_hot_monitor.sv"
sys.path.insert(0, str(SIGN_FIRST))
import replay_sign_first as sign


def locate_sources(args, baseline):
    files = {}
    for name, expected in baseline.items():
        candidates = (args.native / name, *(root / name for root in args.sources), *sign.AVC.rglob(name))
        original = next((p for p in candidates if p.is_file() and sign.digest(p) == expected), None)
        sign.require(original is not None, f"cannot find exact native replay control source {name}")
        files[name] = original
    return files


def exact_sources(args, baseline):
    files = locate_sources(args, baseline)
    for name, body in overlay(files[ENTROPY].read_bytes()).items():
        path = args.output / name
        path.write_bytes(body)
        files[name] = path
    files[MONITOR.name] = MONITOR
    return files


def build_or_reuse(args, sources):
    if args.reuse_linked is None:
        return sign.compile_sources(args, sources)
    # An instrumented replay can be repeated without a second C++ build.
    # Check every HDL and test-source digest against the linked model's manifest.
    built = args.reuse_linked
    stem = built / "obj/Vsony_native_row_pixels_tb"
    invocation = next(line for line in Path(f"{stem}__verFiles.dat").read_text().splitlines() if line.startswith("C "))
    paths = [Path(value) for value in shlex.split(shlex.split(invocation)[1]) if value.endswith((".sv", ".cpp"))]
    expected = {name: sign.digest(path) for name, path in sources.items()}
    sign.require({path.name: sign.digest(path) for path in paths} == expected and
                 (built / "linked").is_file() and stem.is_file(),
                 "linked model manifest differs from staged replay sources")
    return stem, expected, None, (built / "build-resources.txt").read_text().strip()


def parse_replay_args(description):
    parser = ArgumentParser(description=description)
    for name in ("oracle", "native", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--sources", nargs="+", type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--reserve-available-gib", type=float, default=12)
    parser.add_argument("--min-disk-gib", type=float, default=8)
    parser.add_argument("--reuse-linked", type=lambda value: Path(value).resolve(),
                        help="replay an existing Verilator binary after checking its complete source manifest")
    return parser.parse_args()


def native_inputs(args, baseline_path, baseline_sha):
    baseline, native, sealed = (json.loads(path.read_text()) for path in (baseline_path, sign.NATIVE, sign.CONTROL))
    vectors = args.native / "private-picture-vectors.txt"
    stock_path = args.oracle / "stock.i420"
    sign.require(sign.digest(baseline_path) == baseline_sha and sign.digest(args.native / "lint.vlt") == sign.NATIVE_LINT_SHA and
                 sign.digest(vectors) == baseline["native_vectors_sha256"] == sealed["native_vectors_sha256"] and
                 sign.digest(args.native / sign.NATIVE.name) == sign.digest(sign.NATIVE) == sealed["fresh_native_proof_sha256"] and
                 sign.digest(stock_path) == native["stock_i420_sha256"], "sealed native replay inputs differ")
    case = next(o for o in sealed["observations"] if o["gap_cycles"] == sign.GAP)
    vcl = next(s for s in native["native_slice_boundaries"] if s["first_mb"] == sign.FIRST_MB)
    control = next(s for s in case["slices"] if s["first_mb"] == sign.FIRST_MB)
    profile = next(s for s in case["profile_by_vcl"] if s["first_mb"] == sign.FIRST_MB)
    stock = stock_path.read_bytes()
    full_y, first_y = 3840 * 2160, sign.FIRST_MB // 240 * 16 * 3840
    strip_y = vcl["macroblocks"] // 240 * 16 * 3840
    cb, cr, strip_c = full_y + first_y // 4, full_y + full_y // 4 + first_y // 4, strip_y // 4
    strip = stock[first_y:first_y + strip_y] + stock[cb:cb + strip_c] + stock[cr:cr + strip_c]
    free = shutil.disk_usage(args.output.parent).free
    sign.require(free >= args.min_disk_gib * 2**30, f"disk guard blocked build at {free / 2**30:.2f} GiB")
    return baseline, vectors, vcl, control, profile, strip, free


def verify_native(data, baseline, vcl):
    exact = ("matching_macroblocks", "stock_i420_sha256", "stock_i420_bytes", "decision_commands",
             "bypass_commands", "terminate_commands", "cabac_bits_consumed")
    sign.require(all(data[key] == baseline[key] for key in exact), "native pixels or arithmetic trace differs")
    terminal = [vcl[key] for key in ("actual_end_mb", "ending_cabac_bits", "ending_range", "ending_offset", "picked_source_terminate_bin")]
    sign.require(terminal == baseline["original_positive_terminate"], "original positive VCL4 termination changed")
    return terminal


def main():
    args = parse_replay_args(__doc__)
    baseline, vectors, vcl, control, profile, strip, free = native_inputs(args, CONTROL, CONTROL_SHA)
    args.output.mkdir(mode=0o700)
    model, compiled, memory, resources = build_or_reuse(args, exact_sources(args, baseline["source_sha256"]))
    data = sign.replay(args.output, model, vectors, vcl, control, profile, strip)
    terminal = verify_native(data, baseline, vcl)
    monitor = args.output / "residual-issue-monitor.log"
    buckets, raw = sign.part(data["slice_cycles"], monitor)
    delta = {name: baseline["bridge_cycle_partition"][name] - value for name, value in buckets.items()}
    classes, bypass_terminal = sign.read_classes(args.output / "lookup-classes.log")
    old_classes = baseline["residual_lookup_classes"]
    levels = sign.counters(args.output / "level-hot.log", ("read_requests", "warm_hits", "cold_misses", "mirror_forwards",
                                                          "same_edge_commands", "fallback_lookups", "blocked_commands", "seen_indices"))
    signs = sign.counters(args.output / "sign-first.log", ("dc_offers", "ac_offers", "dc_accepts", "ac_accepts", "direct_commands"))
    sign.require(levels["read_requests"] == old_classes["i16_levels"]["decision_requests"] ==
                 levels["warm_hits"] + levels["cold_misses"] and levels["seen_indices"] == 20 and
                 levels["fallback_lookups"] == classes["i16_levels"]["lookups"] and
                 levels["fallback_lookups"] <= levels["cold_misses"] and
                 levels["mirror_forwards"] + levels["fallback_lookups"] == old_classes["i16_levels"]["lookups"] and
                 sum(row["lookups"] for row in classes.values()) == raw["lookup_cycles"] and
                 all(new["lookups"] == old_classes[name]["lookups"] for name, new in classes.items() if name != "i16_levels") and
                 all(signs[name] == baseline["sign_first"][name] for name in signs if name != "direct_commands"),
                 "lookup, branch coverage, or unaffected worker path accounting differs")
    measured = baseline["slice_cycles"] - data["slice_cycles"]
    sign.require(sum(delta.values()) == measured and measured > 0, "I16 warm context mirror saved no model cycles")
    levels["cold_hits_forwarded_by_current_writeback"] = levels["cold_misses"] - levels["fallback_lookups"]
    result = {"schema": "hawkeye-sony-au0-i16-level-hot-vcl4-v1", "physical": False, "native_au": 0, "native_vcl": 4,
              "gap_cycles": sign.GAP, "control_receipt_sha256": CONTROL_SHA, "native_vectors_sha256": sign.digest(vectors),
              "model_lint_config_sha256": sign.NATIVE_LINT_SHA, "source_sha256": compiled, "original_positive_terminate": terminal,
              "baseline_slice_cycles": baseline["slice_cycles"], "cycles_saved": measured,
              "remaining_cycles_to_32_hz_slot": data["slice_cycles"] - sign.BUDGET, "i16_level_context_mirror": levels,
              "state_valid_bits": 160, "sign_first": signs, "bridge_cycle_partition": buckets, "bridge_cycle_savings": delta,
              "bypass_responses_without_replacement": bypass_terminal, "residual_lookup_classes": classes,
              "bridge_issue_log_sha256": sign.digest(monitor), "level_hot_log_sha256": sign.digest(args.output / "level-hot.log"),
              "build_mem_available_before_compile_kib": memory,
              "build_disk_free_before_compile_bytes": free if args.reuse_linked is None else None,
              "build_resources": resources, "reused_linked_model": args.reuse_linked is not None,
              **{key: value for key, value in data.items() if key != "cycles_saved"}}
    (args.output / "sony-au0-i16-level-hot-vcl4.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"VCL4 {data['slice_cycles']:,} clocks, saved {measured:,}; level mirror {levels}; bridge edge savings {delta}", flush=True)


if __name__ == "__main__":
    main()
