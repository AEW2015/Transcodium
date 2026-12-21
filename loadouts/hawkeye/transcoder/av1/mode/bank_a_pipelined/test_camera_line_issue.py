#!/usr/bin/env python3
"""Exercise two outstanding native line reads and the optional UV strip cache."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess

from stage_camera_line_issue import ADAPTER, ISSUE, stage


HERE = Path(__file__).resolve().parent
HAWKEYE = HERE.parents[3]


def run(tool, environment, work, test, sources, expected):
    testbench = HERE / f"{test}.sv"
    obj = work / f"{test}-obj"
    log = work / f"{test}.log"
    with log.open("w") as out:
        result = subprocess.run([tool, "--binary", "--timing", "--timescale", "1ns/1ns", "-j", "2", "-Wall",
                                 "--top-module", test, "--Mdir", obj, *sources, testbench],
                                env=environment(tool), stdout=out, stderr=subprocess.STDOUT)
    if result.returncode:
        raise SystemExit(log.read_text())
    checked = subprocess.run([obj / f"V{test}"], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    lines = checked.stdout.splitlines()
    if checked.returncode or not lines or lines[0] != expected:
        raise ValueError(checked.stdout)
    return expected, testbench


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.output.resolve()
    work.mkdir()
    tool = Path(shutil.which(args.verilator) or args.verilator).absolute()
    environment = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    staged = work / "uv-strip-adapter"
    stage(staged, use_uv_strip=True)
    stream, issue_test = run(tool, environment, work, "av1_camera_line_issue_tb", [HERE / ISSUE],
                             "AV1_NATIVE_LINE_ISSUE_PASS reads=4 overlap=2 nonterminal_faults=1 terminal_faults=2")
    cache, cache_test = run(tool, environment, work, "av1_camera_uv_strip_tb", [staged / ADAPTER, staged / ISSUE],
                            "AV1_NATIVE_UV_STRIP_PASS native_reads=35 hits=34")
    result = {"scope": "Directed ordered line issue, response drainage, and UV strip reuse",
              "physical_hardware": False, "read_issue": stream, "cache_reuse": cache,
              "staged_adapter": json.loads((staged / "preparation.json").read_text()),
              "test_source_sha256": {path.name: sha256(path.read_bytes()).hexdigest() for path in
                                     (issue_test, cache_test, HERE / "stage_camera_line_issue.py", Path(__file__))}}
    (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
