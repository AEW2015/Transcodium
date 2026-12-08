#!/usr/bin/env python3
"""Check exact C2H range equivalence and compare accepted DMA traffic."""

import argparse
import json
from pathlib import Path
from random import Random
from runpy import run_path
import shutil
import subprocess

from stage_c2h_range import SOURCE, candidate, digest, replace


HERE = Path(__file__).resolve().parent
HAWKEYE = HERE.parents[2]
NATIVE = HAWKEYE / "transcoder/bench/native_dma"
SHELL = HAWKEYE / "transcoder/shell"
TOP = "hawkeye_dma_c2h_tb"
MAX_LENGTH = 0x004C0000


def boundary_vectors():
    rng = Random(294)
    ceiling = 2**64
    limit = 2**32 - 1
    lengths = [0, 1, 31, 32, 33, MAX_LENGTH - 1, MAX_LENGTH, MAX_LENGTH + 1, limit]
    for length in (*lengths, *(rng.randrange(limit + 1) for _ in range(50_000)),
                   *(rng.randrange(MAX_LENGTH + 32) for _ in range(50_000))):
        marker = (length + 31) & ~31
        for span in (0, 3, 4, min(limit, marker + 3), min(limit, marker + 4), limit):
            for base in (0, 1, 32, 2**32, ceiling - 32, max(0, ceiling - marker - 32), max(0, ceiling - marker)):
                yield length, span, base


def compare_ranges():
    count = 0
    for length, span, base in boundary_vectors():
        common = 0 < length <= MAX_LENGTH and base != 0 and base % 32 == 0
        span_needed = ((length + 31) & ~31) + 4
        reference = common and span_needed <= span and base + span_needed < 2**64
        span_budget = (span - 4) & ~31
        address_budget = ((2**64 - 1) ^ base) & ~31
        candidate_ok = common and span >= 4 and length <= span_budget and length <= address_budget
        if reference != candidate_ok:
            raise ValueError(f"C2H bounds differ for length {length}, span {span}, base {base:#x}")
        count += 1
    return count


def replay(args, source, work):
    top = work / f"{TOP}.sv"
    bench = (NATIVE / top.name).read_text()
    bench = replace(bench, ".RANGE_SIZE(64'h1000000),", ".RANGE_BASE(64'h1000000), .RANGE_SIZE(64'h1000000),")
    bench = replace(bench, "25'h05a000", "25'h080000")
    anchor = "        launch(85, 99, 64'h100001000);"
    bench = replace(bench, anchor, """        launch(1, 3, 64'h100001000);
        check_done(1, 0, 0, 0);
        launch(1, 36, 64'hffffffffffffffe0);
        check_done(1, 0, 0, 0);
""" + anchor)
    top.write_text(bench)
    environment = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    tool = Path(shutil.which(args.verilator) or args.verilator).absolute()
    obj = work / "obj"
    log = work / "build.log"
    with log.open("w") as output:
        build = subprocess.run([tool, "--binary", "--timing", "--timescale", "1ns/1ps", "-j", "2", "-Wall",
                                "-Wno-DECLFILENAME", "-Wno-UNUSEDSIGNAL", "-Wno-UNUSEDPARAM", "-Wno-PINCONNECTEMPTY",
                                "-Wno-BLKSEQ", "-Wno-UNSIGNED", "-Wno-SYNCASYNCNET", f"-I{SHELL}",
                                "--top-module", TOP, "--Mdir", obj,
                                SHELL / "hawkeye_mem_pkg.sv", SHELL / "hawkeye_emif_batch.sv", source, top],
                               env=environment(tool), stdout=output, stderr=subprocess.STDOUT)
    if build.returncode:
        raise ValueError(log.read_text())
    run = subprocess.run([obj / f"V{TOP}"], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    end = [line for line in run.stdout.splitlines() if line.startswith("HAWKEYE_C2H_PASS ")]
    if run.returncode or len(end) != 1:
        raise ValueError(run.stdout)
    return end[0], digest(top.read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir()
    reference = HAWKEYE / "quartus/prores-avc-1080p-native-duplex" / SOURCE
    tested = compare_ranges()
    before = reference.read_bytes()
    after = candidate(before)
    records = []
    for label, source in (("reference", before), ("candidate", after)):
        work = out / label
        work.mkdir()
        file = work / Path(SOURCE).name
        file.write_bytes(source)
        records.append(replay(args, file, work))
    if records[0] != records[1]:
        raise ValueError("C2H replay proof differs")
    result = {"scope": "P4 C2H range arithmetic and isolated DMA simulation", "physical_hardware": False,
              "bound_comparisons": tested, "reference_sha256": digest(before), "candidate_sha256": digest(after),
              "simulation_pass": records[0][0], "directed_testbench_sha256": records[0][1]}
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
