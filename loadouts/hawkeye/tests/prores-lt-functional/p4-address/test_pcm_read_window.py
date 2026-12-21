#!/usr/bin/env python3
"""Measure outstanding row-read limits in the exact C8 packed PCM raster reader."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from run import CHECKS, packed_testbench
from stage_c2h_ar import HERE, checked_deck, digest, replace
from test_c2h_burst_width import C8, LATENCIES


READER = "codec-rtl/nv12_coding_unit_reader_window_avc4.sv"
WRAPPER = "codec-rtl/prores_memory_pcm.sv"
WIDTHS = (4, 8, 16)
FAULTS = "P4_REGISTERED_AR_PASS late_last=1 failed_response=1 full_picture_after_fault=1"


def prepare_testbench(path):
    source = packed_testbench(path).read_text()
    for old, new in (
        ("void whole_picture(Vnv12_coding_unit_reader_window_avc4& reader) {",
         "void whole_picture(Vnv12_coding_unit_reader_window_avc4& reader, unsigned latency) {"),
        ("cycle + 3 + (ar % 11 == 0 ? 5 : 0)", "cycle + latency + (ar % 11 == 0 ? 5 : 0)"),
        ("replies.size() <= 8", "replies.size() <= TEST_READ_WINDOW"),
        ("int main() try {", "int main(int argc, char* argv[]) try {\n"
         "    check(argc == 2, \"expected the modeled DDR response latency\");\n"
         "    const unsigned latency = std::stoul(argv[1]);"),
        ("whole_picture(reader);", "whole_picture(reader, latency);"),
    ):
        source = replace(source, old, new)
    path.write_text(source)
    return digest(source.encode())


def exercise(tool, environment, width, reader, testbench, output):
    output.mkdir()
    top = reader.stem
    obj = output / "obj"
    with (output / "build.log").open("wb") as log:
        subprocess.run([tool, "--cc", "--exe", "--build", "-j", "1", "--top-module", top,
                        f"-GREAD_WINDOW={width}", "-CFLAGS", f"-DTEST_READ_WINDOW={width}",
                        "--Mdir", obj, reader, testbench], env=environment,
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
    rows = []
    for latency in LATENCIES:
        log = subprocess.check_output([obj / f"V{top}", str(latency)], env=environment, text=True, timeout=30)
        (output / f"latency-{latency}.log").write_text(log)
        picture, faults = log.splitlines()
        counts = {name: int(value) for name, value in re.findall(r"([a-z_]+)=(\d+)", picture)}
        if (not picture.startswith("P4_REGISTERED_AR_PICTURE ") or tuple(counts) != CHECKS or faults != FAULTS
                or counts["reads"] != 97_920 or counts["samples"] != 3_133_440):
            raise ValueError("packed C8 reader did not verify the full frame and both fault cases")
        rows.append({"minimum_memory_response_cycles": latency, **counts,
                     "duration_ns_at_200_mhz": 5 * counts["cycles"]})
    return rows


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("control", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    _, checked = checked_deck(args.control, C8)
    if checked[WRAPPER].count(b"pcm_coding_unit_reader_avc4 #(.READ_WINDOW(8))") != 1:
        raise ValueError("expected the active eight-read C8 window")
    helper = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](args.verilator)
    environment = helper["verilator_environment"](tool)
    args.output.mkdir()
    testbench = args.output / "packed_reader_tb.cpp"
    testbench_hash = prepare_testbench(testbench)
    cases = {width: exercise(tool, environment, width, args.control / READER, testbench,
                             args.output / str(width)) for width in WIDTHS}
    report = {"scope": "isolated C8 packed PCM reader with ordered synthetic DDR replies and stalls",
              "physical_hardware": False, "base_id": C8, "current_read_window": 8,
              "reader_sha256": digest(checked[READER]), "testbench_sha256": testbench_hash,
              "coverage": FAULTS, "window_sweep": cases}
    (args.output / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    print(args.output / "result.json")


if __name__ == "__main__":
    main()
