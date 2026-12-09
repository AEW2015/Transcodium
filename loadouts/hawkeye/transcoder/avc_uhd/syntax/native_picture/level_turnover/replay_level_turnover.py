#!/usr/bin/env python3
"""Measure one isolated residual level-turnover overlay on the original stressed AU0 VCL4."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import subprocess
import sys

from stage_level_turnover import bridge, level


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[2]
WINDOW = HERE.parent / "window_renorm"
BASE = HERE.parent / "context_handoff/sony-au0-recent-context-vcl4.json"
TOP = "sony_native_row_pixels_tb"
LEVEL = "avc_cabac_i16_dc_level.sv"
BRIDGE = "avc_cabac_residual_context.sv"
RESULT = "sony-au0-level-turnover-vcl4.json"
sys.path.insert(0, str(WINDOW))
from replay_window_native import BUDGET, CONTROL, FIRST_MB, GAP, NATIVE, digest, replay, require


def compile_model(args, baseline):
    source_files = {}
    for name, expected in baseline["paired_source_sha256"].items():
        original = next((p for p in (args.baseline / name, args.native / name, *AVC.rglob(name))
                         if p.is_file() and digest(p) == expected), None)
        require(original is not None, f"could not locate checked recent-context source {name}")
        if name in (BRIDGE, LEVEL):
            path = args.output / name
            path.write_text((bridge if name == BRIDGE else level)(original.read_text()))
            source_files[name] = path
        else:
            source_files[name] = original
    monitor = HERE / "au0_level_turnover_monitor.sv"
    source_files[monitor.name] = monitor
    helper = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = helper["resolve_tool"](args.verilator)
    env = helper["verilator_environment"](verilator)
    options = [verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
               "--output-split", "10000", "--output-split-cfuncs", "1000", "--Mdir", args.output / "obj",
               "--top-module", TOP, f"-I{AVC / 'cabac'}", args.native / "lint.vlt", *source_files.values()]
    with (args.output / "build.log").open("xb") as log:
        subprocess.run(options, stdout=log, stderr=subprocess.STDOUT, env=env, check=True, timeout=240)
    return args.output / "obj" / f"V{TOP}", {name: digest(path) for name, path in source_files.items()}


def check_fallback(args, level_source):
    """Reuse the exhaustive coefficient checker with a driver that holds new requests across replies."""
    cabac_test = AVC / "residual/i16_dc_level_tb.cpp"
    run_dir = args.output / "directed-level"
    run_dir.mkdir(mode=0o700)
    helper = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = helper["resolve_tool"](args.verilator)
    env = helper["verilator_environment"](verilator)
    with (run_dir / "build.log").open("xb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-j", "1",
                        "--top-module", "avc_cabac_i16_dc_level", "--Mdir", run_dir / "obj", level_source, cabac_test],
                       stdout=log, stderr=subprocess.STDOUT, env=env, check=True, timeout=90)
    results = {}
    for stalls in ("0", "3"):
        trace = subprocess.check_output([run_dir / "obj/Vavc_cabac_i16_dc_level", stalls], text=True, timeout=60)
        require(trace.startswith("AVC_I16_DC_LEVEL_PASS signed_cases=65536"), "coefficient fallback regression failed")
        results[stalls] = trace.strip()
    return results


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "baseline", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    baseline, native, sealed = (json.loads(path.read_text()) for path in (BASE, NATIVE, CONTROL))
    require(digest(args.native / NATIVE.name) == digest(NATIVE) == sealed["fresh_native_proof_sha256"],
            "native AU0 reproduction proof differs")
    require(baseline["slice_cycles"] == 9663305 and baseline["original_vcl"] == 4 and baseline["gap_cycles"] == GAP,
            "incorrect recent-context control")
    require(digest(args.baseline / "result.json") == digest(BASE), "recent-context work directory does not bind the sealed receipt")
    vectors = args.native / "private-picture-vectors.txt"
    require(digest(vectors) == sealed["native_vectors_sha256"] == baseline["native_vectors_sha256"], "native VCL4 vectors differ")
    stock = (args.oracle / "stock.i420").read_bytes()
    require(sha256(stock).hexdigest() == native["stock_i420_sha256"], "independent full stock raster changed")
    case = next(o for o in sealed["observations"] if o["gap_cycles"] == GAP)
    vcl = next(s for s in native["native_slice_boundaries"] if s["first_mb"] == FIRST_MB)
    control = next(s for s in case["slices"] if s["first_mb"] == FIRST_MB)
    profile = next(s for s in case["profile_by_vcl"] if s["first_mb"] == FIRST_MB)
    full_y, first_y, strip_y = 3840 * 2160, FIRST_MB // 240 * 16 * 3840, vcl["macroblocks"] // 240 * 16 * 3840
    cb, cr, strip_c = full_y + first_y // 4, full_y + full_y // 4 + first_y // 4, strip_y // 4
    strip = stock[first_y:first_y + strip_y] + stock[cb:cb + strip_c] + stock[cr:cr + strip_c]
    args.output.mkdir(mode=0o700)
    model, compiled = compile_model(args, baseline)
    data = replay(args.output, model, vectors, vcl, control, profile, strip)
    require(data["stock_i420_sha256"] == baseline["stock_i420_sha256"], "coefficient turnover changed the VCL4 pixel hash")
    labels = ("residual_cycles", "requests", "decisions", "bypasses", "responses", "request_response_turnovers",
              "same_edge_arithmetic_issues", "forwarded_current_context_updates", "lookups", "blocked_requests")
    stats = dict(zip(labels, map(int, (args.output / "level-turnover.log").read_text().split()), strict=True))
    old = baseline["issue_attribution"]
    require(stats["requests"] == stats["responses"] == old["requests"] and stats["decisions"] == old["decisions"] and
            stats["bypasses"] == old["bypasses"] and stats["forwarded_current_context_updates"] > 0 and
            stats["same_edge_arithmetic_issues"] > 0 and stats["request_response_turnovers"] > 0,
            "native turnover changed command counts or omitted a new path")
    require(data["slice_cycles"] < baseline["slice_cycles"], "measured turnover did not reduce the original VCL4 cycles")
    fallback = check_fallback(args, args.output / LEVEL)
    result = {"schema": "hawkeye-sony-au0-level-turnover-vcl4-v1", "physical": False,
              "native_au": 0, "native_vcl": 4, "gap_cycles": GAP,
              "control_receipt_sha256": digest(BASE), "control_slice_cycles": baseline["slice_cycles"],
              "original_positive_terminate": baseline["original_positive_terminate"], "source_sha256": compiled,
              "savings_vs_recent_context_cycles": baseline["slice_cycles"] - data["slice_cycles"],
              "remaining_cycles_to_32_hz_slot": data["slice_cycles"] - BUDGET, "turnover": stats,
              "fallback_coefficient_checks": fallback, **data}
    (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")
    print(f"VCL4 {data['slice_cycles']:,}, saved {result['savings_vs_recent_context_cycles']:,}; "
          f"{stats['request_response_turnovers']:,} same-edge requests, {stats['same_edge_arithmetic_issues']:,} arithmetic issues, "
          f"{stats['forwarded_current_context_updates']:,} current updates forwarded", flush=True)


if __name__ == "__main__":
    main()
