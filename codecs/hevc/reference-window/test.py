"""Replay the archived HEVC AXI comparison and optionally sweep cache sizes."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
STREAMING = ROOT / "streaming"
BENCHMARKS = ROOT / "benchmarks" / "streaming"
sys.path[:0] = [str(STREAMING), str(BENCHMARKS)]
from benchmark import model_version
from native_codec_controls import synthesize
from test import build_model, verilator_command


TOP = "hevc_p_reference_window_axi"
RTL = HERE / f"{TOP}.sv"
TB = HERE / "p_reference_window_axi_tb.cpp"
TIME = STREAMING / "verilator_time.cpp"
CACHE_SIZES = (2, 8, 16, 32)
CLOCKS = (100, 200)


def replay(args, directory, cache_lines, sweep):
    directory.mkdir()
    defines = ("-CFLAGS", f"-DCACHE_LINES={cache_lines}")
    if sweep:
        defines += ("-CFLAGS", "-DDECOUPLED_TIMING=1")
    model = build_model(args, TOP, [RTL, TB, TIME], directory,
                        ("-Wno-fatal", "-GWIDTH=3840", "-GHEIGHT=2160", "-GAXI_ID=5",
                         f"-GCACHE_LINES={cache_lines}", "-GWIDE_INTEGER=1", *defines))
    trace = subprocess.check_output([str(model)], text=True)
    measured = {key: int(value) for key, value in (field.split("=") for field in trace.split())}
    if sweep:
        print(f"{cache_lines} cache lines: {trace.strip()}", flush=True)
    else:
        print(trace.split(" request_hash=")[0].strip(), flush=True)
    return measured


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--bash", default="bash", help="MSYS2 Bash on Windows")
    parser.add_argument("--yosys", help="Yosys with Slang, for generic area in the cache sweep")
    parser.add_argument("--benchmark-output", type=Path, help="also run a same-workload cache sweep")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="hevc-reference-") as temp:
        directory = Path(temp)
        archived = replay(args, directory / "archive", 16, False)
        expected = json.loads((HERE / "comparison.json").read_text())["forward"]
        for name, value in expected.items():
            if name != "rtl_sha256" and archived[name] != value:
                raise ValueError(f"{name}: expected {value}, got {archived[name]}")
        if not args.benchmark_output:
            return
        tools = {"verilator": model_version(verilator_command(args, "--version"))}
        if args.yosys:
            tools["yosys"] = model_version([args.yosys, "-V"])
        rows = []
        for cache_lines in CACHE_SIZES:
            counts = replay(args, directory / f"sweep-{cache_lines}", cache_lines, True)
            if (counts["requests"], counts["errors"], counts["drained_aborts"]) != (2456, 8, 5):
                raise ValueError(f"cache size {cache_lines} missed a reference request or error gate")
            rows.append({"cache_lines": cache_lines, **counts,
                         "cycles_per_request": round(counts["cycles"] / counts["requests"], 6),
                         "axi_bytes": counts["axi_words"] * 32,
                         "million_requests_per_second_at_assumed_clock": {
                             clock: round(clock * counts["requests"] / counts["cycles"], 6) for clock in CLOCKS}})
            if args.yosys:
                rows[-1]["generic_synthesis"] = synthesize(args, directory / f"synth-{cache_lines}", TOP, [RTL],
                    ("WIDTH=3840", "HEIGHT=2160", "AXI_ID=5", f"CACHE_LINES={cache_lines}", "WIDE_INTEGER=1"))
        if len({row["request_hash"] for row in rows}) != 1:
            raise ValueError("cache variants did not receive the same request sequence")
    report = {"schema_version": 1, "boundary": "HEVC reference sample window on one committed I420 surface",
              "picture_size": [3840, 2160], "archived_trace_reproduced": archived,
              "clock_scenarios_mhz": CLOCKS, "tools": tools, "cache_sweep": rows,
              "source_sha256": {path.relative_to(ROOT).as_posix(): hashlib.sha256(
                  path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() for path in
                  (RTL, TB, TIME, Path(__file__), BENCHMARKS / "native_codec_controls.py")}}
    args.benchmark_output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
