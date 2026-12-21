#!/usr/bin/env python3
"""Pair the standalone shared I16 map cut with the sealed 8.467M-cycle AU0 VCL4."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import subprocess
import sys

from stage_map_turnover import shared_map


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[2]
WINDOW = HERE.parent / "window_renorm"
CONTROL_LEVEL = HERE.parent / "level_turnover/sony-au0-level-turnover-vcl4.json"
DIRECTED = HERE / "sony-au0-i16-map-turnover-directed.json"
MAP = "avc_cabac_i16_dc_map.sv"
MONITOR = "au0_map_turnover_monitor.sv"
TOP = "sony_native_row_pixels_tb"
RESULT = "sony-au0-i16-map-turnover-vcl4.json"
sys.path.insert(0, str(WINDOW))
from replay_window_native import BUDGET, CONTROL, FIRST_MB, GAP, NATIVE, digest, replay, require


def available_kib():
    return int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines()
                    if line.startswith("MemAvailable:")))


def compile_model(args, baseline, directed):
    source_files = {}
    for name, expected in baseline["source_sha256"].items():
        original = next((p for p in (args.level / name, args.recent / name, args.native / name, *AVC.rglob(name))
                         if p.is_file() and digest(p) == expected), None)
        require(original is not None, f"could not locate the pinned coefficient-turnover source {name}")
        if name == MAP:
            path = args.output / name
            require(expected == directed["control_dc_sha256"], "map control differs from the standalone proof")
            path.write_text(shared_map(original.read_text()))
            require(digest(path) == directed["derived_map_sha256"], "staged map differs from the standalone proof")
            source_files[name] = path
        else:
            source_files[name] = original
    source_files[MONITOR] = HERE / MONITOR
    return compile_sources(args, source_files)


def compile_sources(args, source_files):
    helper = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = helper["resolve_tool"](args.verilator)
    env = helper["verilator_environment"](verilator)
    options = ["/usr/bin/time", "-f", "maxrss_kib=%M elapsed_seconds=%e", "-o", args.output / "build-resources.txt",
               verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
               "--output-split", "10000", "--output-split-cfuncs", "1000", "--Mdir", args.output / "obj",
               "--top-module", TOP, f"-I{AVC / 'cabac'}", args.native / "lint.vlt", *source_files.values()]
    memory_before = available_kib()
    if args.reserve_available_gib is not None:
        # The prior compile peaked below 0.3 GiB. Leave 0.5 GiB above the requested reserve.
        require(memory_before >= 1048576 * args.reserve_available_gib + 524288,
                f"memory guard blocked this compile with {memory_before / 1048576:.2f} GiB available")
    with (args.output / "build.log").open("xb") as log:
        subprocess.run(options, stdout=log, stderr=subprocess.STDOUT, env=env, check=True, timeout=300)
    (args.output / "linked").write_text("Verilator C++ link complete\n")
    resources = (args.output / "build-resources.txt").read_text().strip()
    print(f"Sony map compile linked, {resources}", flush=True)
    return args.output / "obj" / f"V{TOP}", {name: digest(path) for name, path in source_files.items()}, memory_before, resources


def counters(path, names):
    return dict(zip(names, map(int, path.read_text().split()), strict=True))


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "recent", "level", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--reserve-available-gib", type=float, help="minimum RAM to leave available to concurrent jobs")
    args = parser.parse_args()
    baseline, directed, native, sealed = (json.loads(path.read_text()) for path in (CONTROL_LEVEL, DIRECTED, NATIVE, CONTROL))
    require(digest(args.native / NATIVE.name) == digest(NATIVE) == sealed["fresh_native_proof_sha256"] and
            digest(args.level / CONTROL_LEVEL.name) == digest(CONTROL_LEVEL), "native or coefficient-turnover source proof differs")
    require(baseline["slice_cycles"] == 8467741 and directed["control_native_receipt_sha256"] == digest(CONTROL_LEVEL),
            "standalone map proof does not bind the sealed coefficient-turnover control")
    vectors = args.native / "private-picture-vectors.txt"
    require(digest(vectors) == sealed["native_vectors_sha256"], "sealed original AU0 fixture differs")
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
    model, compiled, memory_before, resources = compile_model(args, baseline, directed)
    data = replay(args.output, model, vectors, vcl, control, profile, strip)
    require(data["stock_i420_sha256"] == baseline["stock_i420_sha256"] and
            data["cabac_bits_consumed"] == baseline["cabac_bits_consumed"], "map turnover changed VCL4 pixels or bit count")
    labels = ("residual_cycles", "requests", "decisions", "bypasses", "responses", "request_response_turnovers",
              "same_edge_arithmetic_issues", "forwarded_current_context_updates", "lookups", "blocked_requests")
    stats = counters(args.output / "level-turnover.log", labels)
    map_labels = ("dc_map_requests", "ac_map_requests", "dc_map_turnovers", "ac_map_turnovers",
                  "same_edge_arithmetic_issues", "context_lookups", "response_edges_without_offer")
    maps = counters(args.output / "map-turnover.log", map_labels)
    old = baseline["turnover"]
    require(all(stats[k] == old[k] for k in ("requests", "decisions", "bypasses", "responses")) and
            all(maps[k] > 0 for k in ("dc_map_turnovers", "ac_map_turnovers")),
            "native map turnover changed operation counts or missed a new path")
    result = {"schema": "hawkeye-sony-au0-i16-map-turnover-vcl4-v1", "physical": False,
              "native_au": 0, "native_vcl": 4, "gap_cycles": GAP,
              "control_receipt_sha256": digest(CONTROL_LEVEL), "control_slice_cycles": baseline["slice_cycles"],
              "directed_map_receipt_sha256": digest(DIRECTED), "original_positive_terminate": baseline["original_positive_terminate"],
              "source_sha256": compiled, "savings_vs_coefficient_turnover_cycles": baseline["slice_cycles"] - data["slice_cycles"],
              "remaining_cycles_to_32_hz_slot": data["slice_cycles"] - BUDGET, "turnover": stats, "map_attribution": maps,
              "build_mem_available_before_compile_kib": memory_before, "build_resources": resources, **data}
    (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")
    print(f"VCL4 {data['slice_cycles']:,}, saved {result['savings_vs_coefficient_turnover_cycles']:,}; "
          f"DC {maps['dc_map_turnovers']:,} and AC {maps['ac_map_turnovers']:,} same-edge map requests", flush=True)


if __name__ == "__main__":
    main()
