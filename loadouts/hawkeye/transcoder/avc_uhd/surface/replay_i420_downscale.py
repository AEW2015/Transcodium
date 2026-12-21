#!/usr/bin/env python3
"""Exercise the joined Sony I420 writer and scaler on two original RTL captures."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess

from replay_i420_scale import OUTPUTS, SCALED_BYTES, SOURCES as SCALE_SOURCES
from replay_i420_store import FRAME_BYTES, HERE, INPUTS, digest


TOP = "avc_uhd_i420_downscale"
SOURCES = (HERE / f"{TOP}.sv", HERE / "avc_uhd_i420_store.sv", HERE / "i420_downscale_tb.cpp",
           *(path for path in SCALE_SOURCES if path.suffix == ".sv"))


def main():
    parser = ArgumentParser(description=__doc__)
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
    with (work / "build.log").open("wb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "-j", "1", "-Wall", "-Wno-UNUSEDSIGNAL",
                        "--top-module", TOP, "--Mdir", work / "obj", *SOURCES], env=env(verilator),
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    captures = [work / f"{picture}.i420" for picture in OUTPUTS]
    with (work / "test.log").open("w") as log:
        subprocess.run([work / "obj" / f"V{TOP}", args.native_b, args.native_p, *captures], check=True,
                       stdout=log, stderr=subprocess.STDOUT)
    for path, expected in zip(captures, OUTPUTS.values(), strict=True):
        if path.stat().st_size != SCALED_BYTES or digest(path) != expected:
            raise ValueError(f"{path.name} differs from the independent RTL scaler capture")

    observations = {}
    for name, line in zip(("write-fault", "same-instance-retry"), (work / "test.log").read_text().splitlines(), strict=True):
        label, *numbers = line.split()
        b_cycles, p_cycles, overlap, b_writes, p_writes, peak_b, peak_ar = map(int, numbers)
        if (label != name or not 0 < b_cycles < p_cycles or overlap < 1 or b_writes != FRAME_BYTES // 32 or
                (peak_b, peak_ar) != (8, 4)):
            raise ValueError(f"unexpected paired I420 retirement: {line}")
        if name == "write-fault" and not 1 <= p_writes <= 8:
            raise ValueError(f"the second surface escaped the failed write fence: {line}")
        if name == "same-instance-retry" and p_writes != b_writes:
            raise ValueError(f"retry produced an incomplete second surface: {line}")
        observations[name] = {"b_retired_cycle": b_cycles, "p_retired_cycle": p_cycles,
                              "next_picture_chunks_during_pending_older_read": overlap,
                              "b_writes": b_writes, "p_writes": p_writes, "peak_pending_write_responses": peak_b,
                              "peak_pending_read_bursts": peak_ar}

    result = {"scope": "Joined native I420 writer, modeled Bank A shared data and exact UHD-to-1080p scaler",
              "hardware_run": False, "native_capture_sha256": INPUTS, "scaled_capture_sha256": OUTPUTS,
              "reserved_bytes_per_slot": 2**24, "alias_offer_blocked": True,
              "younger_write_fault_preserves_older_frame": True, "same_instance_retry": True,
              "observations": observations,
              "source_sha256": {path.name: digest(path) for path in (*SOURCES, Path(__file__))}}
    (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
