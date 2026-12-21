#!/usr/bin/env python3
"""Verify native P4 coefficient adaptation using the shared LEVEL lookup."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess

from stage import replace
from stage_c2h_ar import HERE, checked_deck, digest
from stage_verify_compare import PARENT


COMMON = HERE.parents[2] / "quartus/common-pr/tests"
HELPER = COMMON / "v17_level_lookup.py"
BENCH = COMMON / "level_equivalence_tb.sv"
SOURCE = "codec-rtl/prores_coefficients.sv"
SOURCE_SHA = "9d4f5bbe2efdf0ff0308700ae6d46decf0d5abad33c371dfba7b6a4fafc8c367"
RECEIPT = HERE / "level-compare-comparison.json"


def candidate(original):
    if digest(original) != SOURCE_SHA:
        raise ValueError("expected the exact P4 ProRes coefficient decoder")
    helpers = run_path(str(HELPER))
    updated, accepted, overwide = helpers["classify"](original.decode())
    vectors = "\n".join(f'{(len(bits) + 7) // 8} {status} {int(bits.ljust(128, "0"), 2):032x}'
                        for status, bits in helpers["vectors"]()).encode() + b"\n"
    source = updated.encode()
    evidence = {"control_sha256": digest(original), "candidate_sha256": digest(source),
                "accepted_width_codewords": accepted, "overwide_codewords": overwide,
                "helper_sha256": digest(HELPER.read_bytes()), "testbench_sha256": digest(BENCH.read_bytes()),
                "vectors_sha256": digest(vectors)}
    return source, vectors, evidence


def compare(control, output, verilator):
    _, sources = checked_deck(control, PARENT)
    original = sources[SOURCE]
    updated, vectors, evidence = candidate(original)
    output.mkdir()
    path = output / Path(SOURCE).name
    path.write_bytes(updated)
    reference = output / "reference_coefficients.sv"
    reference.write_text(replace(original.decode(), "module prores_coefficients (", "module prores_coefficients_v16 ("))
    stimulus = output / "vectors.txt"
    stimulus.write_bytes(vectors)
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    obj = output / "obj"
    with (output / "build.log").open("w") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "--top-module", BENCH.stem,
                        "--timescale-override", "1ns/1ps", "--Mdir", obj, reference, path, BENCH], env=environment,
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
    run = subprocess.run([obj / f"V{BENCH.stem}", f"+vectors={stimulus}"], cwd=output, text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    (output / "run.log").write_text(run.stdout)
    run.check_returncode()
    observed = re.search(r"^LEVEL_PREFIX_HANDSHAKE_PASS (.+)$", run.stdout, re.M)
    if not observed:
        raise ValueError("the native P4 LEVEL comparison did not finish")
    result = {"scope": "P4 ProRes LEVEL lookup and streamed differential", "base_id": PARENT, "hardware_run": False,
              **evidence, "observed": observed.group(1)}
    target = output / RECEIPT.name
    target.write_text(json.dumps(result, indent=2) + "\n")
    if RECEIPT.exists() and json.loads(RECEIPT.read_text()) != result:
        raise ValueError("the P4 LEVEL comparison differs from the checked receipt")
    print(target)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    compare(args.control.resolve(), args.output.resolve(), args.verilator)
