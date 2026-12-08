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

from stage import stage


HERE = Path(__file__).resolve().parent
HAWKEYE = HERE.parents[2]
QUARTUS = HAWKEYE / "quartus"
RECIPE = QUARTUS / "prores-hevc-1080p-native-duplex"
SOURCE = "codec-rtl/nv12_coding_unit_reader_window.sv"
MODULE = "nv12_coding_unit_reader_window"
TESTBENCH = HERE / "reader_tb.cpp"
EXPECTED = HERE / "comparison.json"
CHECKS = ("reads", "samples", "cycles", "stalled_ar", "stalled_samples", "maximum_debt")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def simulate(tool, environment, source, output):
    output.mkdir()
    model = output / "obj"
    with (output / "build.log").open("wb") as log:
        subprocess.run([tool, "--cc", "--exe", "--build", "-j", "2", "--top-module", MODULE,
                        "--Mdir", model, source, TESTBENCH], env=environment, stdout=log,
                       stderr=subprocess.STDOUT, check=True, timeout=180)
    transcript = subprocess.check_output([model / f"V{MODULE}"], text=True, timeout=30)
    (output / "run.log").write_text(transcript)
    picture, faults = transcript.splitlines()
    counts = {name: int(value) for name, value in re.findall(r"([a-z_]+)=(\d+)", picture)}
    if not picture.startswith("P4_REGISTERED_AR_PICTURE ") or tuple(counts) != CHECKS:
        raise ValueError("unexpected reader comparison transcript")
    if faults != "P4_REGISTERED_AR_PASS late_last=1 failed_response=1 full_picture_after_fault=1":
        raise ValueError("reader did not verify both fault cases and full-picture recovery")
    return counts


def run(work, tool):
    preparation = runpy.run_path(str(QUARTUS / "prepare.py"))
    p4_manifest = RECIPE / "manifest.json"
    p4 = json.loads(p4_manifest.read_text())
    common = preparation["RECIPE"] / "manifest.json"
    preparation["checked_file"](common, p4["base_manifest_sha256"])
    sources = preparation["checked_sources"](RECIPE, p4, json.loads(common.read_text()))
    reference = sources[SOURCE]
    verilator_environment = runpy.run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    environment = verilator_environment(tool)
    work.mkdir(parents=True)
    prototype = work / reference.name
    stage(reference, prototype)
    original = simulate(tool, environment, reference, work / "control")
    candidate = simulate(tool, environment, prototype, work / "prototype")
    return {
        "scope": "isolated P4 NV12 reader simulation, with synthetic DDR data and ordered responses",
        "physical_hardware": False,
        "prototype_routed": False,
        "p4_control_base_id": p4["base_id"],
        "p4_source_manifest_sha256": digest(p4_manifest),
        "control_reader_sha256": digest(reference),
        "prototype_reader_sha256": digest(prototype),
        "testbench_sha256": digest(TESTBENCH),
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
    args = parser.parse_args()
    tool = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    report = run(args.work.resolve(), tool)
    (args.work / "comparison.json").write_text(json.dumps(report, indent=2) + "\n")
    if report != json.loads(EXPECTED.read_text()):
        raise SystemExit("comparison differs from the checked receipt")
    print(args.work / "comparison.json")
