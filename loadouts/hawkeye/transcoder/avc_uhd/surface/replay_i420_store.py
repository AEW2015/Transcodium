#!/usr/bin/env python3
"""Replay accepted Sony B and P rasters through the fenced I420 surface store."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
SOURCES = (HERE / "avc_uhd_i420_store.sv", HERE / "i420_store_tb.cpp")
FRAME_BYTES = 3840 * 2160 * 3 // 2
INPUTS = {
    "native_b": "f72591c48093afab676694cf89625df3af2351f5fb05ce1ecf3db753d99f3c58",
    "native_p": "1da02c1fe49e2e4e2eb82ef7082312149b251b0ccc970968c49ea6cdb6454fd2",
}


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (*INPUTS, "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--writer", type=lambda value: Path(value).resolve(), default=SOURCES[0])
    parser.add_argument("--expect-prefetch", action="store_true")
    args = parser.parse_args()
    for name, expected in INPUTS.items():
        path = getattr(args, name)
        if path.stat().st_size != FRAME_BYTES or digest(path) != expected:
            raise ValueError(f"{name} does not match the accepted native RTL capture")

    work = args.output
    work.mkdir(mode=0o700)
    sources = (args.writer, SOURCES[1])
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    env = run_path(str(HERE.parents[2] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    top = "avc_uhd_i420_store"
    with (work / "build.log").open("wb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--assert", "-j", "1", "-Wall", "--top-module", top,
                        "--Mdir", work / "obj", *sources], env=env(verilator),
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    prefetch = ["--prefetch"] if args.expect_prefetch else []
    trace = subprocess.check_output([work / "obj" / f"V{top}", args.native_b, args.native_p, *prefetch], text=True)
    (work / "test.log").write_text(trace)
    results = {}
    expected_units = (("native-b", FRAME_BYTES // 32), ("native-p-stalled", FRAME_BYTES // 32),
                      ("ddr-fault", 8), ("native-p-retry", FRAME_BYTES // 32))
    for (name, expected), line in zip(expected_units, trace.splitlines(), strict=True):
        label, *numbers = line.split()
        cycles, beats, responses, maximum, *accepted = map(int, numbers)
        if (label != name or beats != responses or beats != expected or not 1 <= maximum <= 8 or
                len(accepted) != int(args.expect_prefetch)):
            raise ValueError(f"unexpected I420 surface completion: {line}")
        results[name] = {"cycles": cycles, "exact_aligned_32_byte_writes": beats, "responses_retired_before_completion": responses,
                         "peak_pending_responses": maximum}
        if name != "ddr-fault":
            results[name]["model_service_fps_at_125_mhz"] = 125e6 / cycles
        if accepted:
            results[name]["accepted_input_chunks"] = accepted[0]
    result = {"scope": "Arria 10 design simulation of the native Sony I420 macroblock-to-memory fence",
              "hardware_run": False, "width": 3840, "height": 2160, "surface_bytes": FRAME_BYTES,
              "native_capture_sha256": INPUTS, "rejected_misalignment_extent_and_chunk_order": True,
              "same_instance_retry_after_write_error": True,
              "source_sha256": {path.name: digest(path) for path in (*sources, Path(__file__))},
              "observations": results}
    (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
