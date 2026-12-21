#!/usr/bin/env python3
"""Compare the original P4 row writer and its independently buffered ingress."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess

from stage_c2h_ar import HERE, PARENT, checked_deck, digest
from stage_writer_ingress import BUFFER, BUFFER_SHA, WRITER, candidate


BENCH = HERE / "writer_ingress_tb.cpp"


def run(control, output, tool):
    _, sources = checked_deck(control)
    original = sources[WRITER]
    rtl = candidate(original)
    if digest(sources[BUFFER]) != BUFFER_SHA:
        raise ValueError("expected the exact P4 ready/valid elastic buffer")
    output.mkdir(parents=True)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    stalls = {}
    for name, source in (("control", original), ("candidate", rtl)):
        work = output / name
        work.mkdir()
        writer = work / Path(WRITER).name
        writer.write_bytes(source)
        module = writer.stem
        obj = work / "obj"
        with (work / "build.log").open("w") as log:
            subprocess.run([tool, "--cc", "--exe", "--build", "--assert", "-j", "2", "--top-module", module,
                            "--Mdir", obj, control / BUFFER, writer, BENCH],
                           env=environment, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
        run_log = work / "run.log"
        with run_log.open("w") as log:
            result = subprocess.run([obj / f"V{module}"], stdout=log, stderr=subprocess.STDOUT, timeout=45)
        if result.returncode:
            raise ValueError(f"{name} row writer simulation failed, see {run_log}")
        prefix = r"^P4_WRITER_INGRESS_PASS lines=97200 bytes=3110400 stalls=(\d+) "
        matches = re.findall(prefix + "independent_aw_w=1 quiesce=1 fault_cases=5 recovery=1$", run_log.read_text(), re.M)
        if len(matches) != 1:
            raise ValueError(f"{name} did not complete the full writer regression")
        stalls[name] = int(matches[0])
    return {"scope": "P4 fused NV12 row writer with a standalone two-entry registered ingress buffer",
            "base_id": PARENT, "physical_hardware": False, "control_sha256": digest(original),
            "candidate_sha256": digest(rtl), "buffer_sha256": BUFFER_SHA, "bench_sha256": digest(BENCH.read_bytes()),
            "checked_lines": 97200, "checked_bytes": 3110400, "input_stall_cycles": stalls,
            "control_and_candidate_checks": ["exact whole NV12 frame", "independent AW and W backpressure",
                                             "decode-done and quiesce drain", "collision and malformed token",
                                             "decoder error, B error and incomplete frame", "next frame recovery"]}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path, help="packed-address P4 model-project directory")
    parser.add_argument("output", type=Path, help="new scratch directory for both row-writer models")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    tool = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    receipt = run(args.control.resolve(), args.output.resolve(), tool)
    result = args.output / "result.json"
    result.write_text(json.dumps(receipt, indent=2) + "\n")
    if receipt != json.loads((HERE / "writer-ingress-comparison.json").read_text()):
        raise ValueError("row-writer ingress comparison differs from the checked receipt")
    print(result)
