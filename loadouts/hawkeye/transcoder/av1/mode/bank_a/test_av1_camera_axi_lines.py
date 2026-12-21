#!/usr/bin/env python3
"""Check word routing, line reuse, fault drainage and lease fencing under stalls."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
HAWKEYE = HERE.parents[3]
TOP = "av1_camera_axi_lines"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.output.resolve()
    work.mkdir()
    tool = Path(shutil.which(args.verilator) or args.verilator).absolute()
    environment = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    sources = (HERE / f"{TOP}.sv", HERE / f"{TOP}_tb.cpp")
    log = work / "build.log"
    obj = work / "obj"
    with log.open("w") as out:
        built = subprocess.run([tool, "--cc", "--exe", "--build", "-j", "2", "-Wall", "--top-module", TOP,
                                "--Mdir", obj, *sources], env=environment(tool), stdout=out, stderr=subprocess.STDOUT)
    if built.returncode:
        raise SystemExit(log.read_text())
    word_responses, line_reads, ar_stalls, rsp_stalls, faults = map(
        int, subprocess.check_output([obj / f"V{TOP}"], text=True).split())
    result = {"scope": "Standalone dual tile-to-Bank A line read and fence behavior", "physical_hardware": False,
              "word_responses": word_responses, "line_reads": line_reads, "ar_stalls": ar_stalls,
              "response_stalls": rsp_stalls, "reported_faults": faults,
              "source_sha256": {path.name: sha256(path.read_bytes()).hexdigest() for path in (*sources, Path(__file__))}}
    (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
