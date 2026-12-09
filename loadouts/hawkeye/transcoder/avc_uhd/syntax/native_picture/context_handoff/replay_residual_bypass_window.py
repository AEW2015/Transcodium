#!/usr/bin/env python3
"""Replay original Sony AU0 VCL4 with the verified fused window and direct bypass bridge."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
import sys

from stage_residual_bypass_feedback import BRIDGE, CONTROL_BRIDGE_SHA256, HERE, candidate, controls


WINDOW = HERE.parent / "window_renorm"
DIRECTED = HERE / "sony-au0-residual-bypass-feedback.json"
WINDOW_LEAVES = ("avc_cabac_bin_decoder_window.sv", "avc_cabac_window_reservoir.sv", "au0_window_monitor.sv")
JOINED = HERE / "sony-au0-window-bypass-vcl4.json"
ISSUE_MONITOR = HERE / "au0_residual_issue_monitor.sv"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text())


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def issue_accounting(path):
    line, = path.read_text().splitlines()
    counts = {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)}
    phase_counts = ("worker_no_offer", "requests", "lookup_cycles", "command_issued", "command_blocked",
                    "response_consumed", "response_blocked", "response_not_ready")
    require(sum(counts[key] for key in phase_counts) == counts["cycles"] and counts["requests"] == counts["response_consumed"] and
            counts["decisions"] + counts["bypasses"] == counts["requests"] and
            counts["decisions"] == counts["warm_lookups"] + counts["cold_lookups"] + counts["direct_recent"] and
            counts["lookup_cycles"] == counts["warm_lookups"] + counts["cold_lookups"] + counts["lookup_not_ready"],
            "residual phase accounting did not cover the complete original slice")
    return counts


def replay(args):
    sys.path.insert(0, str(WINDOW))
    helpers = run_path(str(WINDOW / "replay_window_native.py"))
    stock_path = args.oracle / "stock.i420"
    vectors = args.native / "private-picture-vectors.txt"
    native_file, sealed_file = (helpers[key] for key in ("NATIVE", "CONTROL"))
    native, sealed = read(native_file), read(sealed_file)
    window = read(args.window_receipt)
    baseline = window["results"]["fused"]
    baseline_sources = baseline["compiled_sha256"]
    require(window["native_au"] == 0 and window["native_vcl"] == 4 and window["physical"] is False and
            window["gap_cycles"] == helpers["GAP"] and window["sealed_context_handoff_sha256"] == digest(sealed_file) and
            baseline_sources[BRIDGE] == CONTROL_BRIDGE_SHA256 and
            all(digest(WINDOW / name) == baseline_sources[name] for name in WINDOW_LEAVES),
            "expected the source-pinned original VCL4 fused-window result")
    require(digest(args.native / native_file.name) == digest(native_file) == sealed["fresh_native_proof_sha256"] and
            digest(args.context / sealed_file.name) == digest(sealed_file) and digest(vectors) == sealed["native_vectors_sha256"] and
            digest(stock_path) == native["stock_i420_sha256"], "original AU0 fixture or source proof differs")

    old_bridge, _ = controls()
    patched = candidate(old_bridge)
    patched_sha = sha256(patched).hexdigest()
    directed = read(DIRECTED)
    require(directed["control_bridge_sha256"] == CONTROL_BRIDGE_SHA256 and directed["candidate_bridge_sha256"] == patched_sha and
            directed["directed"]["responses"] >= 1000, "the direct-bypass leaf differs from the directed proof")
    recent_receipt = getattr(args, "recent_receipt", None)
    if recent_receipt:
        from stage_residual_recent_context import ENTROPY, candidate as recent_context, enable_entropy
        joined = read(JOINED)
        require(joined["paired_source_sha256"] == {**baseline_sources, BRIDGE: patched_sha} and
                joined["standalone_window_receipt_sha256"] == digest(args.window_receipt) and
                joined["directed_bypass_receipt_sha256"] == digest(DIRECTED),
                "the previously verified direct-bypass and fused-window join differs")
        recent = read(recent_receipt)
        replacement_bridge = recent_context(patched)
        require(recent["control_bridge_sha256"] == patched_sha and
                recent["candidate_bridge_sha256"] == sha256(replacement_bridge).hexdigest() and
                recent["baseline_directed_sha256"] == digest(DIRECTED) and recent["directed"]["owner_invalidations"] == 4,
                "the opt-in context bridge differs from its directed proof")

    first_mb = helpers["FIRST_MB"]
    case = next(row for row in sealed["observations"] if row["gap_cycles"] == helpers["GAP"])
    vcl = next(row for row in native["native_slice_boundaries"] if row["first_mb"] == first_mb)
    control = next(row for row in case["slices"] if row["first_mb"] == first_mb)
    profile = next(row for row in case["profile_by_vcl"] if row["first_mb"] == first_mb)
    stock = stock_path.read_bytes()
    width, height, mb_columns = 3840, 2160, 240
    luma = width * height
    start_y = first_mb // mb_columns * 16 * width
    size_y = vcl["macroblocks"] // mb_columns * 16 * width
    cb, cr = luma, luma + luma // 4
    strip = (stock[start_y:start_y + size_y] + stock[cb + start_y // 4:cb + (start_y + size_y) // 4] +
             stock[cr + start_y // 4:cr + (start_y + size_y) // 4])
    require(sha256(strip).hexdigest() == baseline["stock_i420_sha256"], "standalone fused VCL4 stock strip differs")

    args.output.mkdir(mode=0o700)
    replacement = args.output / BRIDGE
    replacement.write_bytes(replacement_bridge if recent_receipt else patched)
    compile_model = helpers["compile_model"]
    original_source = helpers["source_path"]

    def source_path(name, expected, paths):
        path = original_source(name, expected, paths)
        if name == BRIDGE:
            require(expected == CONTROL_BRIDGE_SHA256 and path.read_bytes() == old_bridge,
                    "the window model selected a different residual bridge")
            return replacement
        return path

    compile_model.__globals__["source_path"] = source_path
    expected_sources = {**baseline_sources, BRIDGE: patched_sha}
    if recent_receipt:
        original_entropy = compile_model.__globals__["entropy"]
        expected_sources[BRIDGE] = digest(replacement)

        def attributed_entropy(text, fuse):
            generated = original_entropy(text, fuse)
            require(sha256(generated.encode()).hexdigest() == joined["paired_source_sha256"][ENTROPY],
                    "the standalone fused entropy stack changed")
            combined = (enable_entropy(generated) + "\n/* verilator lint_off DECLFILENAME */\n" +
                        ISSUE_MONITOR.read_text() + "\n/* verilator lint_on DECLFILENAME */\n")
            expected_sources[ENTROPY] = sha256(combined.encode()).hexdigest()
            return combined

        compile_model.__globals__["entropy"] = attributed_entropy
    model, compiled = compile_model(args, args.output, sealed, True)
    require(compiled == expected_sources, "unexpected change to the source-pinned fused model")
    result = helpers["replay"](args.output, model, vectors, vcl, control, profile, strip)
    outcome = {"scope": "original Sony AU0 VCL4 with the fused CABAC window and direct residual bypass bridge",
               "physical_hardware": False, "native_access_unit": 0, "original_vcl": 4, "gap_cycles": helpers["GAP"],
               "baseline_window_slice_cycles": baseline["slice_cycles"],
               "cycles_saved_vs_fused_window": baseline["slice_cycles"] - result["slice_cycles"],
               "cycles_remaining_to_32_fps_budget": max(0, result["slice_cycles"] - helpers["BUDGET"]),
               "paired_source_sha256": compiled, "standalone_window_receipt_sha256": digest(args.window_receipt),
               "directed_bypass_receipt_sha256": digest(DIRECTED), "native_vectors_sha256": digest(vectors),
               "original_positive_terminate": window["original_positive_terminate"], **result}
    if recent_receipt:
        issue = issue_accounting(args.output / "residual-issue-monitor.log")
        baseline_vcl = next(row for row in case["profile_by_vcl"] if row["first_mb"] == first_mb)
        require(issue["decisions"] == baseline_vcl["residual_arithmetic_commands"]["decision"] and
                issue["bypasses"] == baseline_vcl["residual_arithmetic_commands"]["bypass"],
                "native residual syntax operation totals changed")
        outcome.update(scope="opt-in latest residual context on original Sony AU0 VCL4 with fused arithmetic",
                       baseline_joined_receipt_sha256=digest(JOINED), baseline_joined_slice_cycles=joined["slice_cycles"],
                       cycles_saved_vs_fused_and_bypass=joined["slice_cycles"] - result["slice_cycles"],
                       prior_synchronous_context_cycles=baseline_vcl["residual_arithmetic_commands"]["decision"],
                       issue_attribution=issue, issue_monitor_sha256=digest(ISSUE_MONITOR),
                       directed_recent_context_sha256=digest(recent_receipt))
    target = args.output / "result.json"
    target.write_text(json.dumps(outcome, indent=2) + "\n")
    print(target)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "context", "bypass", "window_receipt", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--recent-receipt", type=Path, help="enable the directed recent-context leaf and phase monitor")
    replay(parser.parse_args())
