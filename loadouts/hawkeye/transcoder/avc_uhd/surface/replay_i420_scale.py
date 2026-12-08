#!/usr/bin/env python3
"""Replay captured native Sony pictures through the fenced I420 reader and RTL scaler."""

import argparse
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess

from replay_i420_store import FRAME_BYTES, HERE, INPUTS, digest


QUARTUS = HERE.parents[2] / "quartus"
SOURCES = (
    HERE / "avc_uhd_i420_scale.sv",
    HERE / "i420_scale_tb.cpp",
    QUARTUS / "hevc-av1-uhd-p8/route-rtl/linear_surface_stream_ahead.sv",
    QUARTUS / "hevc-av1-1080p-native-duplex/codec-rtl/planar_box2_packed.sv",
)
OUTPUTS = {
    "b": "3a5f3dcf002c381a6c19b2889b468bae67a3338ad8f69584fc0547785bc61ec9",
    "p": "75f45cd1e6480c396c1042799b06b9a11b40c83a5204c48b511dadae4fee669f",
}
SCALED_BYTES = FRAME_BYTES // 4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (*INPUTS, "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    for name, expected in INPUTS.items():
        path = getattr(args, name)
        if path.stat().st_size != FRAME_BYTES or digest(path) != expected:
            raise ValueError(f"{name} does not match the accepted native RTL capture")

    work = args.output
    work.mkdir(mode=0o700)
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    env = run_path(str(HERE.parents[2] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    top = "avc_uhd_i420_scale"
    with (work / "build.log").open("wb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "-j", "1", "-Wall", "-Wno-UNUSEDSIGNAL",
                        "--top-module", top, "--Mdir", work / "obj", *SOURCES], env=env(verilator),
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    captures = [work / f"{picture}.i420" for picture in OUTPUTS]
    trace = subprocess.check_output([work / "obj" / f"V{top}", args.native_b, args.native_p, *captures], text=True)
    (work / "test.log").write_text(trace)
    for path, expected in zip(captures, OUTPUTS.values(), strict=True):
        if path.stat().st_size != SCALED_BYTES or digest(path) != expected:
            raise ValueError(f"{path.name} differs from the independent RTL scaler capture")

    observations = {}
    cases = ("native-b", "native-p-stalled", "ddr-fault", "native-p-retry")
    for name, line in zip(cases, trace.splitlines(), strict=True):
        label, *numbers = line.split()
        cycles, pixels, bursts, beats, maximum = map(int, numbers)
        if label != name or beats != bursts * 8 or not 1 <= maximum <= 4:
            raise ValueError(f"unexpected I420 reader completion: {line}")
        if name == "ddr-fault":
            if not (0 < pixels < SCALED_BYTES and 512 < beats < FRAME_BYTES // 32):
                raise ValueError(f"unexpected I420 reader fault boundary: {line}")
        elif pixels != SCALED_BYTES or beats != FRAME_BYTES // 32:
            raise ValueError(f"incomplete I420 frame: {line}")
        observations[name] = {"cycles": cycles, "exact_output_samples": pixels, "accepted_bursts": bursts,
                              "responses_retired_before_completion": beats, "peak_pending_bursts": maximum}

    result = {"scope": "Arria 10 design simulation of the native Sony fenced I420 memory reader and UHD-to-HD scaler",
              "hardware_run": False, "input_dimensions": [3840, 2160], "output_dimensions": [1920, 1080],
              "native_capture_sha256": INPUTS, "scaled_capture_sha256": OUTPUTS,
              "rejected_misaligned_surface": True, "same_instance_retry_after_read_error": True,
              "source_sha256": {path.name: digest(path) for path in (*SOURCES, HERE / "replay_i420_store.py", Path(__file__))},
              "observations": observations}
    (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
