#!/usr/bin/env python3
"""Check addressed NV12 samples and slice merge timing without the PCIe model."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import subprocess


HERE = Path(__file__).resolve().parent
DONOR = HERE.parents[2] / "agilex5-hevc-av1"
NV12_BYTES = 1920 * 1080 * 3 // 2
SOURCES = ("prores_uhd_parser", "prores_coefficients", "prores_idct8_1d", "prores_idct8x8",
           "prores_plane_decode", "prores_frame_decode", "prores_frame_half_nv12", "prores_nv12",
           "prores_half_nv12_columns")


def digest(data):
    return sha256(data).hexdigest()


def build_simulator(build, out):
    manifest = json.loads((build / "build-inputs.json").read_text())
    source = build / "sources"
    files = [source / (name + ".sv") for name in SOURCES]
    worker = source / "prores_frame_decode_worker.sv"
    if worker.exists():
        files.append(worker)
    for path in files:
        if digest(path.read_bytes()) != manifest["built_sources"][path.name]:
            raise ValueError(f"Changed module in {path}")
    tool = Path(manifest["command"][0])
    command = [str(tool), "--assert", "--cc", "--exe", "--build", "-j", "2", "--Mdir", str(out / "obj"),
               "--top-module", "prores_frame_half_nv12", "-CFLAGS", "-DPRORES_HD_TEST",
               *(str(path) for path in files), str(DONOR / "verify/prores_frame_decode_tb.cpp")]
    env = dict(os.environ)
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    with (out / "build.log").open("w") as log:
        subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    return command


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--detail", type=Path, help="codec lane's generated detail-full directory")
    args = parser.parse_args()
    build, out = (path.resolve() for path in (args.build, args.output))
    out.mkdir(parents=True)
    donor = runpy.run_path(str(DONOR / "work/prores/dual-packet-slot-next/replay.py"))
    inputs = []
    metadata = {}
    for name in ("original", "held-out"):
        archive, _, hashes = donor["INPUTS"][name]
        for path, expected in hashes.items():
            if digest(path.read_bytes()) != expected:
                raise ValueError(f"Changed fixture {path}")
        inputs.append((name, archive / "cases.txt"))
        metadata.update({str(path): value for path, value in hashes.items()})
    if args.detail:
        root = args.detail.resolve()
        receipt = json.loads((root / "result.json").read_text())
        if digest((root / "scaled.nv12").read_bytes()) != receipt["scaled_nv12_sha256"]:
            raise ValueError("Changed high-detail oracle")
        inputs.append(("high-detail", root / "cases.txt"))
        metadata[str(root / "scaled.nv12")] = receipt["scaled_nv12_sha256"]

    cases = out / "cases.txt"
    expected_nv12 = bytearray()
    with cases.open("w") as table:
        for name, source in inputs:
            _, packet, offset, size, nv12, nv12_offset, _ = source.read_text().splitlines()[0].split()
            print(name, packet, offset, size, nv12, nv12_offset, 0, NV12_BYTES, -1, file=table)
            offset = int(nv12_offset)
            expected_nv12.extend(Path(nv12).read_bytes()[offset:offset + NV12_BYTES])
        name, source = inputs[0]
        _, packet, offset, size, nv12, nv12_offset, _ = source.read_text().splitlines()[0].split()
        print("header_read_error", packet, offset, size, nv12, nv12_offset, 9, 0, 0, file=table)

    compile_cmd = build_simulator(build, out)
    capture = out / "capture.nv12"
    replay_cmd = [str(out / "obj/Vprores_frame_half_nv12"), str(cases), str(capture)]
    with (out / "replay.log").open("w") as log:
        subprocess.run(replay_cmd, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=1200)
    if capture.read_bytes() != expected_nv12:
        raise ValueError("The fenced NV12 surfaces differ from the oracle")
    results = []
    fields = ("status", "samples", "cycles", "reads", "bytes_read", "request_wait", "response_wait", "output_wait")
    for line in (out / "replay.log").read_text().splitlines():
        stalled, name, *values = line.split()
        results.append({"stalled": bool(int(stalled)), "name": name, **dict(zip(fields, map(int, values), strict=True))})
    report = {"scope": "ProRes compressed packet to 1080p NV12 with deterministic request/response delay and stalls",
              "build": compile_cmd, "run": replay_cmd, "cases_sha256": digest(cases.read_bytes()),
              "input_hashes": metadata, "capture_sha256": digest(expected_nv12), "results": results}
    (out / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    print(out / "result.json")


if __name__ == "__main__":
    main()
