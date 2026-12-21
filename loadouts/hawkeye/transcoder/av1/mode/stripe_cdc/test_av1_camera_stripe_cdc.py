#!/usr/bin/env python3
"""Verify the native ordered stripe reader across P1's two clock domains."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
HAWKEYE = HERE.parents[3]
READER = HERE.parent / "stripe_prefetch/av1_camera_stripe_reader.sv"
NATIVE = HAWKEYE / "quartus/prores-hevc-1080p/pcm-rtl"
MANIFEST = HAWKEYE / "quartus/prores-av1-1080p-native-duplex/manifest.json"
TOP = "av1_camera_stripe_cdc_tb"


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.output.resolve()
    work.mkdir(mode=0o700)
    native = tuple(NATIVE / name for name in ("native_stream_async_fifo.sv", "surface_axi_clock_bridge.sv"))
    manifest = json.loads(MANIFEST.read_text())["source_files"]
    for path in native:
        if digest(path) != manifest[f"codec-rtl/{path.name}"]:
            raise ValueError(f"{path.name} differs from the active P1 manifest")
    prefetch = json.loads(READER.with_name("camera-stripe-buffer-result.json").read_text())["source_sha256"]
    if digest(READER) != prefetch[READER.name]:
        raise ValueError("stripe reader differs from the directed read verification")
    sources = (*native, READER, HERE / f"{TOP}.sv")
    tool = Path(shutil.which(args.verilator) or args.verilator).absolute()
    environment = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    build_log = work / "build.log"
    with build_log.open("w") as stream:
        build = subprocess.run([tool, "--binary", "--timing", "--assert", "-Wall", "-j", "1",
                                "-Wno-PINCONNECTEMPTY", "-Wno-DECLFILENAME", "-Wno-TIMESCALEMOD",
                                "--top-module", TOP, "--Mdir", work / "obj", *sources],
                               env=environment(tool), stdout=stream, stderr=subprocess.STDOUT)
    if build.returncode:
        raise SystemExit(build_log.read_text())
    run = subprocess.run([work / f"obj/V{TOP}"], cwd=work, text=True, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT)
    output = run.stdout
    (work / "run.log").write_text(output)
    if run.returncode:
        raise SystemExit(output)
    runs = [tuple(map(int, match)) for match in re.findall(r"^STRIPE_CDC (\d+) (\d+) (\d+) (\d+) (\d+)$", output, re.M)]
    if [run[:3] for run in runs] != [(0, 0, 5760), (1, 1, 8), (16, 0, 5040)]:
        raise ValueError("expected successful full and partial stripes and one drained read fault")
    (totals,) = re.findall(r"^STRIPE_CDC_TOTAL (\d+) (\d+) (\d+) (\d+) (\d+)$", output, re.M)
    report = {"scope": "Ordered stripe reads through the existing P1 surface AXI bridge",
              "physical_hardware": False, "codec_clock_hz": 125000000, "memory_clock_hz": 200000000,
              "ar_fifo_depth": 4, "r_fifo_depth": 8, "programmed_memory_delay_cycles": [38, 42],
              "runs": [dict(zip(("stripe", "injected_rresp_error", "checked_lines", "native_reads", "codec_cycles"),
                                run, strict=True)) for run in runs],
              "totals": dict(zip(("peak_codec_outstanding", "peak_native_outstanding", "native_ar_stall_cycles", "native_r_stall_cycles",
                                   "codec_store_stall_cycles"), map(int, totals), strict=True)),
              "source_sha256": {path.name: digest(path) for path in (*sources, Path(__file__))}}
    result = json.dumps(report, indent=2) + "\n"
    (work / "result.json").write_text(result)
    print(result, end="")


if __name__ == "__main__":
    main()
