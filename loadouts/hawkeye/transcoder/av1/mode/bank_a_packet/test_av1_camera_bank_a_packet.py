#!/usr/bin/env python3
"""Replay live camera packets on one bounded same-clock Bank A AXI lane."""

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
CLOCK_HZ = 125_000_000
COUNTERS = ("frame", "packet_bytes", "packet_last_cycle", "surface_release_cycle", "done_accept_cycle",
            "left_logical_reads", "right_logical_reads", "native_line_reads", "native_latency_cycles_sum",
            "native_latency_cycles_min", "native_latency_cycles_max", "native_ar_stall_cycles",
            "native_r_stall_cycles", "output_stall_cycles", "surface_y", "surface_uv")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def build(verilator, work):
    tile = run_path(str(MODE / "buffered_borders/test_av1_camera_buffered_autoborders.py"))["codec_sources"]()
    packet = (*tile, AV1 / "prefix/av1_camera_frame_prefix.sv", AV1 / "entropy/av1_two_tile_obu.sv",
              MODE / "frame/av1_camera_nv12_source.sv", MODE / "frame/av1_camera_buffered_frame.sv",
              MODE / "packet/av1_camera_packet_prefix.sv", MODE / "camera_packet/av1_camera_buffered_packet.sv")
    packet_receipt = MODE / "camera_packet/camera-buffered-packet-result.json"
    bank = MODE / "bank_a/av1_camera_axi_lines.sv"
    bank_receipt = MODE / "bank_a/camera-bank-a-line-result.json"
    for sources, receipt in ((packet, packet_receipt), ((bank,), bank_receipt)):
        verified = json.loads(receipt.read_text())["source_sha256"]
        for path in sources:
            if digest(path) != verified.get(path.name):
                raise ValueError(f"{path.name} differs from its sealed camera verification")
    sources = (*packet, bank, HERE / "av1_camera_bank_a_packet.sv", HERE / f"{TOP}.sv", HERE / f"{TOP}.cpp")
    tool = Path(shutil.which(verilator) or verilator).absolute()
    environment = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule UNUSEDSIGNAL -file "*/av1_tile_range_writer.sv"\n')
    md = work / "obj"
    log = work / "build.log"
    with log.open("w") as output:
        result = subprocess.run([tool, "--cc", "--exe", "--build", "-j", "1", "--output-split", "10000",
                                 "-Wall", "-Wno-PINCONNECTEMPTY", "--top-module", TOP, "--Mdir", md,
                                 f"-I{AV1 / 'quality'}", f"-I{AV1 / 'entropy'}", lint,
                                 *(path for path in sources if path.suffix != ".svh")],
                                env=environment(tool), stdout=output, stderr=subprocess.STDOUT)
    if result.returncode:
        raise SystemExit("\n".join(log.read_text().splitlines()[-40:]))
    return md / f"V{TOP}", (*sources, Path(__file__)), (packet_receipt, bank_receipt)


def replay(model, source, fixture, packets, latency, jitter, log):
    with log.open("w") as stream:
        subprocess.run([model, source, fixture, str(len(packets)), str(latency), str(jitter)], stdout=stream, check=True)
    frames = []
    for line, expected in zip(log.read_text().splitlines(), packets, strict=True):
        frame = dict(zip(COUNTERS, map(int, line.split()), strict=True))
        if frame["frame"] != len(frames) or frame["packet_bytes"] != len(expected):
            raise ValueError("unexpected packet replay log")
        if frame["native_latency_cycles_min"] < latency or frame["native_latency_cycles_max"] > latency + jitter:
            raise ValueError("observed return timing does not match the bounded profile")
        frame["packet_sha256"] = sha256(expected).hexdigest()
        frame["cache_hits"] = frame["left_logical_reads"] + frame["right_logical_reads"] - frame["native_line_reads"]
        frame["serialized_native_read_floor_cycles"] = (
            frame["native_latency_cycles_sum"] + 2 * (frame["native_line_reads"] - 1))
        frames.append(frame)
    worst = max(frame["surface_release_cycle"] for frame in frames)
    total_cycles = sum(frame["surface_release_cycle"] for frame in frames)
    return {"configured_latency_cycles_min": latency, "configured_latency_cycles_max": latency + jitter,
            "matched_packet_bytes": sum(frame["packet_bytes"] for frame in frames),
            "matched_packet_stream_sha256": sha256(b"".join(packets)).hexdigest(),
            "native_line_reads": sum(frame["native_line_reads"] for frame in frames),
            "measured_minimum_return_cycles": min(frame["native_latency_cycles_min"] for frame in frames),
            "measured_maximum_return_cycles": max(frame["native_latency_cycles_max"] for frame in frames),
            "worst_frame_cycles": worst, "model_worst_frame_fps": CLOCK_HZ / worst,
            "model_mean_service_fps": CLOCK_HZ * len(frames) / total_cycles,
            "worst_frame_cycle_margin_32fps": CLOCK_HZ // 32 - worst, "frames": frames}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scaler_nv12", type=Path)
    parser.add_argument("camera_replay", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--frames", type=int, default=6)
    parser.add_argument("--latency-cycles", type=int, default=38)
    parser.add_argument("--jitter-cycles", type=int, default=4)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if not 1 <= args.latency_cycles <= 512 or not 0 <= args.jitter_cycles <= 512:
        parser.error("choose latency and jitter within the bounded test range")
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
    model, sources, checks = build(args.verilator, work)
    primary = replay(model, args.scaler_nv12, fixture, packets, args.latency_cycles, args.jitter_cycles, work / "bank.log")
    diagnostic = replay(model, args.scaler_nv12, fixture, packets[:1], 4, 3, work / "bank-fast.log")
    report = {"scope": "Live complete AV1 packets on one same-clock 256-bit Bank A lane",
              "physical_hardware": False, "clock_hz": CLOCK_HZ,
              "memory_model": "One outstanding 256-bit AXI line, deterministic AR and packet stalls, no CDC",
              "source_nv12_prefix_sha256": raw_source.hexdigest(), "reference_receipt_sha256": digest(receipt),
              "bounded_bank_a": primary, "low_latency_diagnostic": diagnostic,
              "previous_verification_sha256": {path.name: digest(path) for path in checks},
              "source_sha256": {path.name: digest(path) for path in sources}}
    result = json.dumps(report, indent=2) + "\n"
    (work / "result.json").write_text(result)
    print(result, end="")


if __name__ == "__main__":
    main()
