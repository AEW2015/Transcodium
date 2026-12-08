#!/usr/bin/env python3
"""Compare the routed P4 reader source and the registered-address prototype."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess

from stage import PACKED_SOURCE, SCALAR_SOURCE, replace, stage


HERE = Path(__file__).resolve().parent
HAWKEYE = HERE.parents[2]
QUARTUS = HAWKEYE / "quartus"
RECIPE = QUARTUS / "prores-hevc-1080p-native-duplex"
TESTBENCH = HERE / "reader_tb.cpp"
CHECKS = ("reads", "samples", "cycles", "stalled_ar", "stalled_samples", "maximum_debt")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def packed_testbench(output):
    source = TESTBENCH.read_text().replace("Vnv12_coding_unit_reader_window", "Vnv12_coding_unit_reader_window_avc4")
    source = replace(source, "            check(samples < Samples && reader.sample_data == expected_sample(samples), \"raster coding-unit sample differs\");\n"
                     "            check(reader.sample_last == (samples == Samples - 1), \"wrong end-of-picture sample\");\n"
                     "            ++samples;", """            check(samples <= Samples - 4, "extra packed raster coding-unit samples");
            for (unsigned lane = 0; lane < 4; ++lane) {
                check(((reader.sample_data >> (lane * 8)) & 255) == expected_sample(samples + lane),
                      "packed raster coding-unit sample differs");
            }
            samples += 4;
            check(reader.sample_last == (samples == Samples), "wrong end-of-picture sample");""")
    output.write_text(source)
    return output


def simulate(tool, environment, source, testbench, output):
    output.mkdir()
    model = output / "obj"
    module = source.stem
    with (output / "build.log").open("wb") as log:
        subprocess.run([tool, "--cc", "--exe", "--build", "-j", "2", "--top-module", module,
                        "--Mdir", model, source, testbench], env=environment, stdout=log,
                       stderr=subprocess.STDOUT, check=True, timeout=180)
    transcript = subprocess.check_output([model / f"V{module}"], text=True, timeout=30)
    (output / "run.log").write_text(transcript)
    picture, faults = transcript.splitlines()
    counts = {name: int(value) for name, value in re.findall(r"([a-z_]+)=(\d+)", picture)}
    if not picture.startswith("P4_REGISTERED_AR_PICTURE ") or tuple(counts) != CHECKS:
        raise ValueError("unexpected reader comparison transcript")
    if faults != "P4_REGISTERED_AR_PASS late_last=1 failed_response=1 full_picture_after_fault=1":
        raise ValueError("reader did not verify both fault cases and full-picture recovery")
    return counts


def run(work, tool, *, scalar=False):
    preparation = runpy.run_path(str(QUARTUS / "prepare.py"))
    p4_manifest = RECIPE / "manifest.json"
    p4 = json.loads(p4_manifest.read_text())
    common = preparation["RECIPE"] / "manifest.json"
    preparation["checked_file"](common, p4["base_manifest_sha256"])
    sources = preparation["checked_sources"](RECIPE, p4, json.loads(common.read_text()))
    reference = sources[SCALAR_SOURCE if scalar else PACKED_SOURCE]
    verilator_environment = runpy.run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    environment = verilator_environment(tool)
    work.mkdir(parents=True)
    prototype = work / reference.name
    stage(reference, prototype)
    testbench = TESTBENCH if scalar else packed_testbench(work / "packed_reader_tb.cpp")
    original = simulate(tool, environment, reference, testbench, work / "control")
    candidate = simulate(tool, environment, prototype, testbench, work / "prototype")
    return {
        "scope": ("isolated P4 NV12 reader simulation, with synthetic DDR data and ordered responses" if scalar else
                  "isolated active four-byte P4 NV12 reader simulation with synthetic DDR data and ordered responses"),
        "physical_hardware": False,
        "prototype_routed": False,
        "p4_control_base_id": p4["base_id"],
        "p4_source_manifest_sha256": digest(p4_manifest),
        "control_reader_sha256": digest(reference),
        "prototype_reader_sha256": digest(prototype),
        "testbench_sha256": digest(testbench),
        "control": original,
        "prototype": candidate,
        "additional_cycles_with_test_backpressure": candidate["cycles"] - original["cycles"],
        "control_and_prototype_checks": ["all addresses and coded samples in raster order", "stable AR and sample while stalled",
                                         "at most eight accepted outstanding reads", "late RLAST and failed RRESP drain",
                                         "full-picture recovery after both fault cases"],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="new scratch directory for both model builds")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--scalar", action="store_true", help="reproduce the historical unused scalar-reader experiment")
    args = parser.parse_args()
    tool = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    report = run(args.work.resolve(), tool, scalar=args.scalar)
    (args.work / "comparison.json").write_text(json.dumps(report, indent=2) + "\n")
    expected = HERE / ("comparison.json" if args.scalar else "packed-comparison.json")
    if report != json.loads(expected.read_text()):
        raise SystemExit("comparison differs from the checked receipt")
    print(args.work / "comparison.json")
