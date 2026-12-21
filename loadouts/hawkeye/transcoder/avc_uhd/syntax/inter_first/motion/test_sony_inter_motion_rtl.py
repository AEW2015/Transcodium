#!/usr/bin/env python3
"""Replay both first original Sony inter predictors through a clamped RTL fetch interface."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))
from probe_sony_inter import PLANE, digest, require


TOP = "avc_uhd_inter_first_predict"
SOURCE = HERE.parent / "sony-first-inter.json"


def vectors(work, trace, sealed):
    patches = {}
    for _, poc, plane, packed in PLANE.findall(trace.read_text()):
        key, data = (int(poc), int(plane)), bytes.fromhex(packed)
        require(key not in patches or patches[key] == data, "inconsistent stock predictor trace")
        patches[key] = data
    require(set(patches) == {(-2, 0), (-2, 1), (-2, 2), (3, 0), (3, 1), (3, 2)},
            "expected both complete stock pre-residual macroblocks")
    fixture = work / "private-prediction.txt"
    with fixture.open("x") as output:
        for case in sealed["cases"]:
            expected = b""
            for plane in case["predicted_planes"]:
                data = patches[case["poc"], plane["plane"]]
                require(len(data) == plane["matched_samples"] and sha256(data).hexdigest() == plane["sample_sha256"],
                        "stock predictor samples differ from sealed oracle")
                expected += data
            print(case["native_access_unit"], case["mv_x_qpel"], case["mv_y_qpel"], expected.hex(), file=output)
    return fixture


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="new private scratch directory")
    parser.add_argument("inter_work", type=Path, help="pinned original P/B source oracle run")
    parser.add_argument("native_picture_work", type=Path, help="verified native RTL I-picture replay")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    sealed = json.loads(SOURCE.read_text())
    frame = args.native_picture_work / "rtl-gaps-0.i420"
    require(digest(frame) == sealed["reference_rtl_i420_sha256"],
            "reference must be the verified native RTL I-picture")
    trace = args.inter_work / "inter-probe.log"
    fixture = vectors(work, trace, sealed)
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    env = runpy.run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    sources = [HERE / f"{TOP}.sv", HERE / f"{TOP}_tb.cpp"]
    with (work / "build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-j", "2", "--Mdir", work / "obj",
                        "--top-module", TOP, *sources], env=env(verilator), stdout=output, stderr=subprocess.STDOUT,
                       check=True, timeout=180)
    executable = work / "obj" / f"V{TOP}"
    observations = []
    for gap in (0, 3):
        report = subprocess.check_output([executable, frame, fixture, str(gap)], text=True, timeout=30)
        (work / f"gaps-{gap}.log").write_text(report)
        results = [list(map(int, line.split())) for line in report.splitlines()]
        require(results == [[1, 384, 9728, 992], [3, 384, 384, 0]],
                "incomplete native B/P prediction or clamped fetch coverage")
        observations.append({"gap_cycles": gap, "cases": [
            {"native_au": au, "matched_i420_samples": samples, "reference_fetches": fetches, "clamped_fetches": clamped}
            for au, samples, fetches, clamped in results], "directed_error_cases": 2})
    receipt = {"scope": "Standalone first native Sony P/B motion predictor RTL over verified native I420 reference",
               "physical_hardware": False, "continuous_inter_cabac_rtl": False, "inter_residual_reconstruction": False,
               "native_reference_i420_sha256": digest(frame), "source_oracle_receipt_sha256": digest(SOURCE),
               "compiled_sources_sha256": {source.name: digest(source) for source in sources},
               "observations": observations}
    destination = work / "sony-inter-motion-rtl.json"
    destination.write_text(json.dumps(receipt, indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
