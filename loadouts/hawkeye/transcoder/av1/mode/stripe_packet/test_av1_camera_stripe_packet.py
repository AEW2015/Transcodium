#!/usr/bin/env python3
"""Check live complete camera packets with automatic same-clock stripe rotation."""

import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
MODE = HERE.parent
AV1 = MODE.parent
HAWKEYE = AV1.parents[1]
TOP = "av1_camera_bank_a_packet_tb"
FRAME_BYTES = 1920 * 1080 * 3 // 2
BASELINE_HARNESS = "9ba6c76a62f5ae3e75f01f81cfaeab8033132ac5d906eec2f840c97102ca50f6"
ORDERED_HARNESS = "b04f0696bf2f9e109e090ba239f395e6267762b1bb3e0651270ee0663a1d31d7"


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def check_sources(sources, receipt):
    verified = json.loads(receipt.read_text())["source_sha256"]
    for path in sources:
        if digest(path) != verified.get(path.name):
            raise ValueError(f"{path.name} differs from the sealed verification")


def build(verilator, work):
    tile = run_path(str(MODE / "buffered_borders/test_av1_camera_buffered_autoborders.py"))["codec_sources"]()
    packet = (*tile, AV1 / "prefix/av1_camera_frame_prefix.sv", AV1 / "entropy/av1_two_tile_obu.sv",
              MODE / "frame/av1_camera_nv12_source.sv", MODE / "frame/av1_camera_buffered_frame.sv",
              MODE / "packet/av1_camera_packet_prefix.sv", MODE / "camera_packet/av1_camera_buffered_packet.sv")
    stripe = tuple(MODE / "stripe_prefetch" / name for name in ("av1_camera_stripe_reader.sv", "av1_camera_stripe_buffer.sv"))
    check_sources(packet, MODE / "camera_packet/camera-buffered-packet-result.json")
    check_sources(stripe, MODE / "stripe_prefetch/camera-stripe-buffer-result.json")

    original = MODE / f"bank_a_packet/{TOP}.cpp"
    ordered = work / "ordered.cpp"
    harness = work / f"{TOP}.cpp"
    first_patch = MODE / "bank_a_issue_packet/two-outstanding-bfm.patch"
    second_patch = HERE / "stripe-bfm.patch"
    if digest(original) != BASELINE_HARNESS:
        raise ValueError("original Bank A harness differs from its verified source")
    subprocess.run(["patch", "--batch", "--silent", "-o", ordered, original, first_patch], check=True)
    if digest(ordered) != ORDERED_HARNESS:
        raise ValueError("generated ordered harness differs from its verified source")
    subprocess.run(["patch", "--batch", "--silent", "-o", harness, ordered, second_patch], check=True)

    sources = (*packet, *stripe, HERE / "av1_camera_stripe_packet.sv", HERE / f"{TOP}.sv", harness)
    tool = Path(shutil.which(verilator) or verilator).absolute()
    environment = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule UNUSEDSIGNAL -file "*/av1_tile_range_writer.sv"\n')
    md = work / "obj"
    log = work / "build.log"
    with log.open("w") as output:
        result = subprocess.run([tool, "--cc", "--exe", "--build", "-j", "1", "-Wall",
                                 "--assert", "-Wno-PINCONNECTEMPTY", "--output-split", "10000",
                                 "--top-module", TOP, "--Mdir", md, f"-I{AV1 / 'quality'}", f"-I{AV1 / 'entropy'}",
                                 lint, *(path for path in sources if path.suffix != ".svh")],
                                env=environment(tool), stdout=output, stderr=subprocess.STDOUT)
    if result.returncode:
        raise SystemExit("\n".join(log.read_text().splitlines()[-40:]))
    return md / f"V{TOP}", (*sources, first_patch, second_patch, Path(__file__))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scaler_nv12", type=Path)
    parser.add_argument("camera_replay", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--frames", type=int, default=1)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.output.resolve()
    work.mkdir(mode=0o700)
    fixture_tools = run_path(str(MODE / "camera_packet/test_av1_camera_buffered_packet.py"))
    fixture, receipt, packets = fixture_tools["write_fixture"](args, work)
    raw_source = sha256()
    with args.scaler_nv12.open("rb") as camera:
        for _ in range(args.frames):
            pixels = camera.read(FRAME_BYTES)
            if len(pixels) != FRAME_BYTES:
                raise ValueError("incomplete source pictures")
            raw_source.update(pixels)
    model, sources = build(args.verilator, work)
    log = work / "bank.log"
    with log.open("w") as stream:
        subprocess.run([model, args.scaler_nv12, fixture, str(args.frames), "38", "4"], stdout=stream, check=True)
    baseline = run_path(str(MODE / "bank_a_packet/test_av1_camera_bank_a_packet.py"))
    counters = (*baseline["COUNTERS"], "sixteen_native_requests_pending_cycles", "activated_stripes",
                "startup_wait_cycles", "later_stripe_wait_cycles")
    frames = []
    for line, expected in zip(log.read_text().splitlines(), packets, strict=True):
        frame = dict(zip(counters, map(int, line.split()), strict=True))
        if frame["frame"] != len(frames) or frame["packet_bytes"] != len(expected) or frame["activated_stripes"] != 17:
            raise ValueError("incomplete exact packet or stripe sequence")
        frame["packet_sha256"] = sha256(expected).hexdigest()
        frames.append(frame)
    worst = max(frame["surface_release_cycle"] for frame in frames)
    clock_hz = baseline["CLOCK_HZ"]
    report = {"scope": "Exact original Blackmagic q120 packets with automatic replaceable source stripes",
              "physical_hardware": False, "clock_hz": clock_hz,
              "memory_model": "One 256-bit response channel, 16 ordered outstanding lines, 38–42-cycle programmed delay",
              "source_nv12_prefix_sha256": raw_source.hexdigest(), "reference_receipt_sha256": digest(receipt),
              "matched_packet_bytes": sum(frame["packet_bytes"] for frame in frames),
              "matched_packet_stream_sha256": sha256(b"".join(packets)).hexdigest(),
              "model_worst_frame_fps": clock_hz / worst, "worst_frame_cycles": worst,
              "worst_frame_cycle_margin_32fps": clock_hz // 32 - worst, "frames": frames,
              "source_sha256": {path.name: digest(path) for path in sources}}
    result = json.dumps(report, indent=2) + "\n"
    (work / "result.json").write_text(result)
    print(result, end="")


if __name__ == "__main__":
    main()
