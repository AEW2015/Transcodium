#!/usr/bin/env python3
"""Verify packet-prefix RTL against the independently decoded q120 camera stream."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import shutil
from struct import pack
import subprocess


HERE = Path(__file__).resolve().parent
MODE = HERE.parent
AV1 = MODE.parent
TOP = "av1_camera_packet_prefix"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def run(reference, output, verilator, ffmpeg):
    expected = json.loads((MODE / "camera-tile-result.json").read_text())["closed_loop_camera"]
    if digest(reference) != expected["camera_rtl_obu_sha256"]:
        raise ValueError("camera stream differs from the independently decoded q120 reference")
    output.mkdir(mode=0o700)
    parse = run_path(str(AV1 / "scan/replay_lossy_range.py"))["obus"]
    frames = output / "frame-obus.bin"
    idx = 0
    with frames.open("wb") as stream:
        for kind, header, payload in parse(reference.read_bytes()):
            if kind != (2, 1, 6)[idx % 3]:
                raise ValueError("expected temporal delimiter, sequence header and one frame")
            idx += 1
            if kind == 6:
                stream.write(pack("<I", len(header) + len(payload)) + header + payload)
    top_source, harness = (HERE / (TOP + extension) for extension in (".sv", "_tb.cpp"))
    mdir = output / "obj"
    verilator = Path(shutil.which(verilator) or verilator).absolute()
    environment = run_path(str(AV1.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    build_log = output / "build.log"
    with build_log.open("w") as log:
        result = subprocess.run([verilator, "--cc", "--exe", "--build", "-j", "2", "-Wall",
                                 "--top-module", TOP, "--Mdir", mdir, top_source, harness],
                                env=environment(verilator), stdout=log, stderr=subprocess.STDOUT)
    if result.returncode:
        raise ValueError(build_log.read_text())
    capture = output / "camera-packets.obu"
    packets, stalls = map(int, subprocess.check_output([mdir / ("V" + TOP), frames, capture], text=True).split())
    if packets * 3 != idx or not stalls or digest(capture) != expected["camera_rtl_obu_sha256"]:
        raise ValueError("packet order, bytes or stall coverage differs from the reference")
    decoders = {}
    for decoder, reference_decode in expected["decoders"].items():
        decoded = output / f"{decoder}.i420"
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-xerror", "-threads", "2", "-f", "obu",
                        "-c:v", decoder, "-i", capture, "-f", "rawvideo", "-pix_fmt", "yuv420p", "-threads", "2",
                        decoded], check=True)
        decoded_hash = digest(decoded)
        if decoded_hash != reference_decode["i420_sha256"]:
            raise ValueError(f"{decoder} output differs from the pinned reference")
        decoders[decoder] = {"i420_sha256": decoded_hash, "bytes": decoded.stat().st_size}
    report = {"scope": "RTL temporal delimiter and sequence header prepended to verified Frame OBU bytes",
              "physical_hardware": False, "packets": packets, "stalled_output_cycles": stalls,
              "packet_bytes": capture.stat().st_size, "camera_rtl_obu_sha256": digest(capture),
              "decoders": decoders, "source_sha256": {path.name: digest(path) for path in (top_source, harness, Path(__file__))}}
    (output / "result.json").write_text(json.dumps(report, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference_obu", type=Path)
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    run(args.reference_obu, args.output, args.verilator, args.ffmpeg)


if __name__ == "__main__":
    main()
