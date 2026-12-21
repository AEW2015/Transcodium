#!/usr/bin/env python3
"""Compare the exact q116 coefficient writer and the timing candidate under stalls."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
from subprocess import run

from replay_wide_av1_transport import HAWKEYE, digest, replace
from stage_p1_q116_coeff_timing import CDF, PARENT, RTL, WRITER, changes
from stage_p1_wide_av1 import HERE, paired_sources


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("control", "candidate", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    base, _, _ = paired_sources(args.control)
    candidate_base, _, _ = paired_sources(args.candidate)
    if base != PARENT:
        raise ValueError("expected the exact q116 control deck")
    args.output.mkdir(mode=0o700)
    control = args.control / "model-project"
    candidate = args.candidate / "model-project"
    rtl, auxiliary = changes(control, args.output / "rom")
    for name, data in {**rtl, **auxiliary}.items():
        if (candidate / name).read_bytes() != data:
            raise ValueError(f"the candidate does not contain the checked coefficient cut at {name}")
    reference_cdf = args.output / "av1_coeff_cdf_control.sv"
    reference_cdf.write_text(replace((control / CDF).read_text(), "module av1_coeff_cdf (",
                                     "module av1_coeff_cdf_control ("))
    reference_writer = args.output / "av1_dc_camera_tile_writer_control.sv"
    writer = replace((control / WRITER).read_text(), "module av1_dc_camera_tile_writer #(",
                     "module av1_dc_camera_tile_writer_control #(")
    reference_writer.write_text(replace(writer, "av1_coeff_cdf coefficients (", "av1_coeff_cdf_control coefficients ("))
    top = HERE / "av1_q116_coeff_timing_tb.sv"
    helper = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))
    verilator = helper["resolve_tool"](args.verilator)
    obj = args.output / "obj"
    sources = [candidate / CDF, candidate / WRITER, candidate / RTL / "av1_dc_mode_intervals.sv",
               candidate / "codec-rtl/av1_tile_range_writer.sv", reference_cdf, reference_writer, top]
    command = [verilator, "--binary", "--timing", "--assert", "--timescale", "1ns/1ns", "-j", "1",
               "-Wno-fatal", "--top-module", top.stem, "--Mdir", obj, f"-I{candidate / RTL}", *sources]
    helper["run_logged"](command, candidate, args.output / "build.log", helper["verilator_environment"](verilator))
    trace = args.output / "test.log"
    with trace.open("wb") as log:
        run([obj / f"V{top.stem}"], cwd=candidate, stdout=log, stderr=log, timeout=120, check=True)
    cases = []
    for line in trace.read_text().splitlines():
        if line.startswith("Q116_COEFF_TIMING_PASS "):
            cases.append({key: int(value) for key, value in (word.split("=") for word in line.split()[1:])})
    if [case["stalls"] for case in cases] != [0, 1]:
        raise ValueError("the coefficient writer did not pass both replay schedules")
    result = {"scope": "q116 coefficient writer with exact adaptive intervals and packed bytes", "physical_hardware": False,
              "control_base_id": base, "candidate_base_id": candidate_base, "testbench_sha256": digest(top),
              "rom_sha256": {name: digest(candidate / name) for name in auxiliary}, "runs": cases}
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
