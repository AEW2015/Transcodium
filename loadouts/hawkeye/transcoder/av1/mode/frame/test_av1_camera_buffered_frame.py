#!/usr/bin/env python3
"""Read real NV12 with two live tiles and check the assembled Frame OBUs."""

import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
from runpy import run_path
import shutil
from struct import pack
import subprocess


HERE = Path(__file__).resolve().parent
MODE = HERE.parent
AV1 = MODE.parent
HAWKEYE = AV1.parents[1]
TOP = "av1_camera_buffered_frame"
FRAME_BYTES = 1920 * 1080 * 3 // 2


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def build(verilator, work):
    primary = MODE / "buffered_borders"
    exact = run_path(str(primary / "test_av1_camera_buffered_autoborders.py"))["codec_sources"]()
    sealed = json.loads((primary / "camera-buffered-autoborders-result.json").read_text())["source_sha256"]
    for path in exact:
        if digest(path) != sealed.get(path.name):
            raise ValueError(f"{path.name} differs from the verified source")
    sources = (*exact, AV1 / "prefix/av1_camera_frame_prefix.sv", AV1 / "entropy/av1_two_tile_obu.sv",
               HERE / "av1_camera_nv12_source.sv", HERE / f"{TOP}.sv", HERE / f"{TOP}_tb.cpp")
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
    return md / f"V{TOP}", (*sources, Path(__file__))


def write_fixture(args, work):
    reference = args.camera_replay / "camera-rtl.obu"
    receipt = args.camera_replay / "result.json"
    ledger = json.loads(receipt.read_text())["closed_loop_camera"]
    if digest(reference) != ledger["camera_rtl_obu_sha256"]:
        raise ValueError("camera OBU input differs from the independently decoded reference")
    prefix = run_path(str(AV1 / "prefix/test_av1_camera_frame_prefix.py"))
    obus = run_path(str(AV1 / "scan/replay_lossy_range.py"))["obus"]
    frame_obus = [header + payload for kind, header, payload in obus(reference.read_bytes()) if kind == 6]
    frame_headers = [fields for fields, _ in prefix["camera_frames"](args.ffmpeg, reference, obus)]
    if not 1 <= args.frames <= len(frame_obus) or len(frame_obus) != len(frame_headers):
        raise ValueError("incomplete camera reference or out-of-range frame count")
    fixture = work / "frames.bin"
    with fixture.open("wb") as stream:
        for fields, obu in zip(frame_headers[:args.frames], frame_obus[:args.frames], strict=True):
            qindex, order, no_update, no_end_update, tile, y0, y1, u, v, sharpness, filter_delta, reduced = fields
            if qindex != 120 or no_update or any((y0, y1, u, v)) or not reduced:
                raise ValueError("frame is outside the fixed q120 camera profile")
            stream.write(pack("<5BI", order, no_end_update, tile, sharpness, filter_delta, len(obu)))
            stream.write(obu)
    return fixture, receipt, frame_obus[:args.frames]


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
    fixture, receipt, frame_obus = write_fixture(args, work)
    raw_source = sha256()
    with args.scaler_nv12.open("rb") as camera:
        for _ in range(args.frames):
            frame = camera.read(FRAME_BYTES)
            if len(frame) != FRAME_BYTES:
                raise ValueError("incomplete source pictures")
            raw_source.update(frame)
    model, sources = build(args.verilator, work)
    log = work / "frames.log"
    with log.open("w") as stream:
        subprocess.run([model, args.scaler_nv12, fixture, str(args.frames)], stdout=stream, check=True)
    frames = []
    for line, expected in zip(log.read_text().splitlines(), frame_obus, strict=True):
        index, size, cycles, left, right, overlap, stalls = map(int, line.split())
        if index != len(frames) or size != len(expected) or not overlap:
            raise ValueError("incomplete concurrent Frame OBU replay")
        frames.append({"frame": index, "frame_obu_bytes": size, "cycles": cycles, "left_memory_beats": left,
                       "right_memory_beats": right, "concurrent_memory_service_cycles": overlap,
                       "output_stall_cycles": stalls, "frame_obu_sha256": sha256(expected).hexdigest()})
    worst = max(frame["cycles"] for frame in frames)
    report = {"scope": "Dual live NV12 tiles with addressed source reads and exact assembled q120 Frame OBUs",
              "physical_hardware": False,
              "memory_model": "Two independent 64-bit read ports, one outstanding per port, bounded request and response stalls",
              "matched_frame_obu_bytes": sum(frame["frame_obu_bytes"] for frame in frames),
              "source_nv12_prefix_sha256": raw_source.hexdigest(), "reference_receipt_sha256": digest(receipt),
              "frames": frames, "worst_frame_cycles": worst, "projected_fps_at_125_mhz": 125e6 / worst,
              "source_sha256": {path.name: digest(path) for path in sources}}
    result = json.dumps(report, indent=2) + "\n"
    (work / "result.json").write_text(result)
    print(result, end="")


if __name__ == "__main__":
    main()
