#!/usr/bin/env python3
"""Measure writer stalls using the already linked eight-lane RTL archive."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
from shutil import disk_usage
import subprocess

from stage_au0_parallel_replay import INCLUDE, MODEL, RTL_STAGE_SHA, TOP, digest, require, serial
from stage_au0_parallel_picture import AVC, HERE, NATIVE, PINS
from verify_au0_parallel_replay import observe


BASE = HERE / "sony-au0-parallel-retimed-native.json"
BASE_SHA = "434498bca5dcd9a14c137dc7a2b2a63af7bbb140d7072a09116f5735ff831b7e"
ATTRIBUTION = HERE / "parallel_writer_attribution.inc"
FIELDS = (
    "pixel_offer", "pixel_accept", "pixel_hold_schedule", "pixel_hold_writer", "pixel_hold_flush", "pixel_hold_adapter", "pixel_hold_other",
    "band_starts", "band_flush", "ownership_grants", "locked_cycles", "request_while_unlocked", "request_while_other_owner",
    "aw_only_blocked", "w_only_blocked", "both_aw_w_blocked", "prevented_next_offer_at_b_credit", "wait_for_band_final_b",
    "aw_w_pairs", "b_retired", "maximum_pending_b", "cross_lane_ready_on_pair", "waiting_at_other_pair",
)


def stage(args, base):
    preflight = args.linked / "sony-au0-parallel-retimed-replay-preflight.json"
    checked = json.loads(preflight.read_text())
    original = args.linked / f"{TOP.stem}.cpp"
    original_include = args.linked / INCLUDE.name
    require(digest(args.linked / "obj" / MODEL) == base["linked_model_sha256"] and digest(preflight) == base["preflight_sha256"] and
            digest(original) == checked["cpp_source_sha256"] and digest(original_include) == checked["driver_include_sha256"],
            "original parallel linked model or driver differs from the native proof")
    cpp = args.output / original.name
    wrapper = serial.change(original.read_text(), f'#include "{MODEL}.h"',
                            f'#include "{MODEL}.h"\n#include "{MODEL}___024root.h"\n'
                            f'#include "{MODEL}_sony_native_row_pixels_tb.h"')
    cpp.write_text(wrapper)
    traces = serial.change(original_include.read_text(), "constexpr unsigned lane_count = 8;",
                           f'constexpr unsigned lane_count = 8;\n#include "{ATTRIBUTION.name}"')
    traces = serial.change(traces, "    WriteModel memory(stock, stalled, false);",
                           "    WriteModel memory(stock, stalled, false);\n    ParallelAttribution attribution;")
    traces = serial.change(traces, "        memory.drive(dut, cycle);\n        dut.eval();",
                           "        memory.drive(dut, cycle);\n        dut.eval();\n        attribution.inspect(dut);")
    traces = serial.change(traces, "<< last_codec << ' ' << peak_live << std::endl;\n            return;",
                           "<< last_codec << ' ' << peak_live << std::endl;\n            attribution.print();\n            return;")
    (args.output / INCLUDE.name).write_text(traces)
    (args.output / ATTRIBUTION.name).write_bytes(ATTRIBUTION.read_bytes())
    return cpp


def build(args, cpp):
    helper = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](args.verilator)
    include = Path(helper["verilator_environment"](tool)["VERILATOR_ROOT"]) / "include"
    obj = args.linked / "obj"
    driver_obj = args.output / "attribution.o"
    binary = args.output / "parallel-attribution"
    resources = args.output / "build.resources"
    with (args.output / "build.log").open("xb") as log:
        subprocess.run(["/usr/bin/time", "-f", "maxrss_kib=%M elapsed_seconds=%e", "-o", resources,
                        args.compiler, "-Os", "-std=c++17", f"-I{obj}", f"-I{include}", f"-I{include / 'vltstd'}",
                        "-c", cpp, "-o", driver_obj], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=60)
        subprocess.run([args.compiler, driver_obj, obj / "verilated.o", obj / "verilated_threads.o", obj / f"{MODEL}__ALL.a",
                        "-pthread", "-lpthread", "-latomic", "-o", binary], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=60)
    print(f"Sony attribution driver linked against unchanged RTL, {resources.read_text().strip()}", flush=True)
    return binary, resources.read_text().strip()


def parse_profiles(lines, expected, base):
    profiles = [list(map(int, row.split()[1:])) for row in lines if row.startswith("PROFILE ")]
    require(len(profiles) == 8 and sorted(row[0] for row in profiles) == list(range(8)), "missing or duplicate native writer lane profile")
    result = []
    for row in sorted(profiles):
        lane, *values = row
        counts = dict(zip(FIELDS, values, strict=True))
        span = expected[lane]
        beats = span["macroblocks"] * 384 // 32
        require(counts["pixel_hold_writer"] == base["observed"]["slices"][lane]["writer_pixel_backpressure_cycles"] and
                counts["pixel_hold_writer"] == counts["pixel_hold_flush"] + counts["pixel_hold_adapter"] + counts["pixel_hold_other"] and
                counts["pixel_offer"] == counts["pixel_accept"] + counts["pixel_hold_schedule"] + counts["pixel_hold_writer"] and
                counts["pixel_accept"] == 24 * span["intra16"] + 12 * span["intra8"] and counts["band_starts"] == span["macroblocks"] // 240 and
                counts["aw_w_pairs"] == counts["ownership_grants"] == counts["b_retired"] == beats and 0 < counts["maximum_pending_b"] <= 8 and
                counts["cross_lane_ready_on_pair"] <= beats and counts["waiting_at_other_pair"] <= counts["request_while_other_owner"],
                "parallel attribution did not reconcile with unchanged lane transactions")
        result.append({"lane": lane, "vcl": lane + 1, **counts})
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "linked", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--compiler", default="g++")
    parser.add_argument("--action", choices=("stage", "replay"), default="stage")
    args = parser.parse_args()
    require(digest(BASE) == BASE_SHA and digest(NATIVE) == PINS[NATIVE], "native shared service control differs")
    base, native = (json.loads(path.read_text()) for path in (BASE, NATIVE))
    original_log = args.linked / "stalled/replay.log"
    require(base["rtl_stage_sha256"] == RTL_STAGE_SHA and base["stalled"] and digest(original_log) == base["replay_log_sha256"],
            "original stalled transcript differs")
    vectors, stock = args.native / "private-picture-vectors.txt", args.oracle / "stock.i420"
    require(digest(vectors) == "bd7ab22c0cbf9302a97d8ea7e82923d9785d53f64083b219850aa9e6abe544ae" and
            digest(stock) == native["stock_i420_sha256"], "original instrumentation fixture changed")
    memory = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemAvailable:")))
    free = disk_usage(args.output.parent).free
    require(args.action != "replay" or (memory >= 13 * 1024**2 and free >= 8 * 1024**3 + 128 * 1024**2),
            "driver compilation and replay require more memory or disk headroom")
    args.output.mkdir(mode=0o700)
    cpp = stage(args, base)
    if args.action == "stage":
        print("Prepared passive writer attribution driver", flush=True)
        return
    binary, resources = build(args, cpp)
    capture, log = args.output / "private-ddr-i420.raw", args.output / "attribution.log"
    with log.open("xb") as stream:
        execution = subprocess.run([binary, vectors, stock, capture, "1"], cwd=args.output,
                                   stdout=stream, stderr=subprocess.STDOUT, timeout=900)
    lines = log.read_text().splitlines()
    require(execution.returncode == 0, f"instrumented native replay failed: {' | '.join(lines[-5:])}")
    actual = [line for line in lines if not line.startswith("PROFILE ")]
    require(actual == original_log.read_text().splitlines() and digest(capture) == base["stock_i420_sha256"],
            "passive attribution changed the exact replay, publication or DDR bytes")
    expected = native["native_slice_boundaries"]
    observed = observe(actual, expected, True)
    profiles = parse_profiles(lines, expected, base)
    obj = args.linked / "obj"
    result = {"schema": "hawkeye-sony-au0-parallel-writer-attribution-v1", "physical": False,
              "native_shared_control_sha256": BASE_SHA, "original_linked_model_sha256": base["linked_model_sha256"],
              "reused_rtl_archive_sha256": digest(obj / f"{MODEL}__ALL.a"),
              "debug_root_header_sha256": digest(obj / f"{MODEL}___024root.h"),
              "debug_row_header_sha256": digest(obj / f"{MODEL}_sony_native_row_pixels_tb.h"),
              "driver_cpp_sha256": digest(cpp), "driver_include_sha256": digest(args.output / INCLUDE.name),
              "attribution_include_sha256": digest(args.output / ATTRIBUTION.name), "build_resources": resources,
              "instrumented_log_sha256": digest(log), "stock_i420_sha256": digest(capture),
              "exact_original_replay_lines": True, "observed": observed, "writer_profiles": profiles}
    (args.output / "sony-au0-parallel-writer-attribution.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"Identical concurrent picture in {observed['publication_cycle']:,} clocks with attributed writer stalls", flush=True)


if __name__ == "__main__":
    main()
