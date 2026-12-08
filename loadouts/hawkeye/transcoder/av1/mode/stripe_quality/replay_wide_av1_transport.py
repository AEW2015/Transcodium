#!/usr/bin/env python3
"""Replay the exact over-budget q120 packet through staged P1 egress and C2H cores."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
HAWKEYE = HERE.parents[3]
TOP = "wide_av1_transport_tb"
CAPACITY = 131072
P1_BASE = "8ad1ec6d3c60110c457d59de9929ac1e67e32cb141a4070be4f37381652df29e"
Q120_OBU_SHA256 = "24574d1287c099d742e56016fa095fde3477357d2effad0033e9d82ed51a33fd"
P1_SOURCES = {
    "rtl/support/hawkeye_mem_pkg.sv": "069d34a532383111947bbdee96b06bb2313985ee28408334896e6497d4b3c31f",
    "codec-rtl/prores_av1_egress_writer.sv": "6dfaa8c21c275ca18e2a166c20342c504f93975189050513519a2059600a28d3",
    "prepared/native_dma/hawkeye_dma_c2h.sv": "e2ced6f20bbde15cf4f2833fc766917ac4390fe53770492a6bf1a132b2421bda",
}


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def replace(source, text, updated, count=1):
    if source.count(text) != count:
        raise ValueError(f"the pinned source changed at {text}")
    return source.replace(text, updated)


def wide_writer(source):
    writer = replace(source, "logic [16:0]", "logic [17:0]", count=2)
    writer = replace(writer, "17'd65536", f"18'd{CAPACITY}", count=2)
    return replace(writer, "17'd0", "18'd0")


def wide_c2h(source):
    return replace(source, "MAX_RESULT = 65536", f"MAX_RESULT = {CAPACITY}")


def stage(project, work):
    if json.loads((project / "preparation.json").read_text())["expected_base_id"] != P1_BASE:
        raise ValueError("expected the source-verified P1 stripe model project")
    package, egress, c2h = (project / name for name in P1_SOURCES)
    for name, expected in P1_SOURCES.items():
        if digest(project / name) != expected:
            raise ValueError(f"pinned P1 source mismatch in {name}")
    writer_path, c2h_path = work / egress.name, work / c2h.name
    writer_path.write_text(wide_writer(egress.read_text()))
    c2h_path.write_text(wide_c2h(c2h.read_text()))
    return package, writer_path, c2h_path


def replay(binary, work, name, payload):
    fixture = work / f"{name}.hex"
    fixture.write_text("\n".join(f"{byte:02x}" for byte in payload) + "\n")
    tested = subprocess.run([binary, f"+packet={fixture}", f"+bytes={len(payload)}"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    (work / f"{name}.log").write_text(tested.stdout)
    proof = re.search(r"WIDE_AV1_TRANSPORT bytes=(\d+) writes=(\d+) reads=(\d+) marker_offset=(\d+)", tested.stdout)
    if tested.returncode or not proof:
        raise ValueError(tested.stdout)
    transferred, writes, reads, marker_offset = map(int, proof.groups())
    aligned = (len(payload) + 31) & ~31
    if (transferred, writes, reads, marker_offset) != (len(payload), aligned // 32, aligned // 32, aligned):
        raise ValueError("transport receipt differs from the input length and native line count")
    return {"bytes": transferred, "ddr_writes": writes, "ddr_reads": reads, "marker_offset": marker_offset}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p1_model_project", type=Path)
    parser.add_argument("held_out_obu", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if digest(args.held_out_obu) != Q120_OBU_SHA256:
        raise ValueError("expected the original 71,442-byte wide q120 packet")
    data = args.held_out_obu.read_bytes()
    work = args.output.resolve()
    work.mkdir(mode=0o700)
    package, writer, c2h = stage(args.p1_model_project.resolve(), work)
    bench = HERE / f"{TOP}.sv"
    tool = Path(shutil.which(args.verilator) or args.verilator).absolute()
    env = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"](tool)
    obj = work / "obj"
    log = work / "build.log"
    with log.open("w") as output:
        build = subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "-Wall", "-Wno-TIMESCALEMOD",
                                "-Wno-PINCONNECTEMPTY", "-Wno-BLKSEQ", "-Wno-UNUSEDSIGNAL", "-Wno-SYNCASYNCNET",
                                "--top-module", TOP, "--Mdir", obj, package, writer, c2h, bench],
                               env=env, stdout=output, stderr=subprocess.STDOUT)
    if build.returncode:
        raise ValueError(log.read_text())
    binary = obj / f"V{TOP}"
    payload = replay(binary, work, "q120-packet", data)
    boundary = replay(binary, work, "maximum-length-pattern", (data * 2)[:CAPACITY])
    receipt = {"scope": "Isolated P1 egress and C2H simulation with stall and byte-enable checks",
               "physical_hardware": False, "packet_capacity_bytes": CAPACITY, "p1_stripe_base_id": P1_BASE,
               "pinned_source_sha256": P1_SOURCES, "bench_sha256": digest(bench),
               "staged_source_sha256": {path.name: digest(path) for path in (writer, c2h)},
               "q120_packet_sha256": Q120_OBU_SHA256, "q120_packet_transport": payload,
               "synthetic_boundary_transport": boundary}
    (work / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
