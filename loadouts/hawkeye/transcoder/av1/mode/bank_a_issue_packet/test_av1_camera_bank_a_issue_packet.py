#!/usr/bin/env python3
"""Compare a depth-two Bank A issuer with the sealed packet and camera fixture."""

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
BASELINE_HARNESS_SHA256 = "9ba6c76a62f5ae3e75f01f81cfaeab8033132ac5d906eec2f840c97102ca50f6"


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def build(verilator, work, uv_strip):
    tile = run_path(str(MODE / "buffered_borders/test_av1_camera_buffered_autoborders.py"))["codec_sources"]()
    packet = (*tile, AV1 / "prefix/av1_camera_frame_prefix.sv", AV1 / "entropy/av1_two_tile_obu.sv",
              MODE / "frame/av1_camera_nv12_source.sv", MODE / "frame/av1_camera_buffered_frame.sv",
              MODE / "packet/av1_camera_packet_prefix.sv", MODE / "camera_packet/av1_camera_buffered_packet.sv")
    reference = MODE / "camera_packet/camera-buffered-packet-result.json"
    verified = json.loads(reference.read_text())["source_sha256"]
    for path in packet:
        if digest(path) != verified.get(path.name):
            raise ValueError(f"{path.name} differs from the sealed camera packet verification")
    stager = MODE / "bank_a_pipelined/stage_camera_line_issue.py"
    adapter_dir = work / "adapter"
    run_path(str(stager))["stage"](adapter_dir, uv_strip)
    original_harness = MODE / f"bank_a_packet/{TOP}.cpp"
    if digest(original_harness) != BASELINE_HARNESS_SHA256:
        raise ValueError("baseline Bank A harness differs from the expected patch input")
    patch_file = HERE / "two-outstanding-bfm.patch"
    harness = work / f"{TOP}.cpp"
    subprocess.run(["patch", "--batch", "--silent", "-o", harness, original_harness, patch_file], check=True)
    sources = (*packet, adapter_dir / "av1_camera_axi_lines.sv", adapter_dir / "av1_camera_line_issue.sv",
               MODE / "bank_a_packet/av1_camera_bank_a_packet.sv", MODE / f"bank_a_packet/{TOP}.sv", harness)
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
    return md / f"V{TOP}", (*sources, stager, patch_file, Path(__file__))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scaler_nv12", type=Path)
    parser.add_argument("camera_replay", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--frames", type=int, default=1)
    parser.add_argument("--latency-cycles", type=int, default=38)
    parser.add_argument("--jitter-cycles", type=int, default=4)
    parser.add_argument("--uv-strip", action="store_true")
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
    model, sources = build(args.verilator, work, args.uv_strip)
    log = work / "bank.log"
    with log.open("w") as stream:
        subprocess.run([model, args.scaler_nv12, fixture, str(args.frames),
                        str(args.latency_cycles), str(args.jitter_cycles)], stdout=stream, check=True)
    baseline = run_path(str(MODE / "bank_a_packet/test_av1_camera_bank_a_packet.py"))
    counters = (*baseline["COUNTERS"], "two_native_requests_pending_cycles")
    frames = []
    for line, expected in zip(log.read_text().splitlines(), packets, strict=True):
        frame = dict(zip(counters, map(int, line.split()), strict=True))
        if frame["frame"] != len(frames) or frame["packet_bytes"] != len(expected) or not frame["two_native_requests_pending_cycles"]:
            raise ValueError("incomplete packet or no overlapping native requests")
        frame["packet_sha256"] = sha256(expected).hexdigest()
        frame["cache_hits"] = frame["left_logical_reads"] + frame["right_logical_reads"] - frame["native_line_reads"]
        frames.append(frame)
    worst = max(frame["surface_release_cycle"] for frame in frames)
    clock_hz = baseline["CLOCK_HZ"]
    report = {"scope": "Live camera packets with two ordered native reads and optional UV strip cache",
              "physical_hardware": False, "clock_hz": clock_hz, "uv_strip_cache": args.uv_strip,
              "configured_latency_cycles_min": args.latency_cycles,
              "configured_latency_cycles_max": args.latency_cycles + args.jitter_cycles,
              "source_nv12_prefix_sha256": raw_source.hexdigest(), "reference_receipt_sha256": digest(receipt),
              "matched_packet_bytes": sum(frame["packet_bytes"] for frame in frames),
              "matched_packet_stream_sha256": sha256(b"".join(packets)).hexdigest(),
              "baseline_bfm_sha256": BASELINE_HARNESS_SHA256,
              "model_worst_frame_fps": clock_hz / worst, "worst_frame_cycles": worst,
              "worst_frame_cycle_margin_32fps": clock_hz // 32 - worst, "frames": frames,
              "staged_adapter": json.loads((work / "adapter/preparation.json").read_text()),
              "source_sha256": {path.name: digest(path) for path in sources}}
    result = json.dumps(report, indent=2) + "\n"
    (work / "result.json").write_text(result)
    print(result, end="")


if __name__ == "__main__":
    main()
