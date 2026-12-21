#!/usr/bin/env python3
"""Check exact full camera tiles with shared chroma and autonomous borders."""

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
TOP = "av1_camera_overlap_tb"
FRAME_BYTES = 1920 * 1080 * 3 // 2


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def codec_sources():
    base = run_path(str(MODE / "buffered/test_av1_camera_buffered.py"))["codec_sources"]()
    measured = json.loads((MODE / "buffered/camera-buffered-result.json").read_text())["source_sha256"]
    for path in base:
        if digest(path) != measured.get(path.name):
            raise ValueError(f"{path.name} differs from the verified buffered codec")
    store = MODE / "borders" / "av1_camera_border_store.sv"
    measured = json.loads((MODE / "borders/camera-autoborders-result.json").read_text())["source_sha256"]
    if digest(store) != measured.get(store.name):
        raise ValueError("border store differs from its verified source")
    return (*base, store, HERE / "av1_camera_buffered_autoborders.sv")


def build(verilator, work):
    harness = MODE / "overlap" / f"{TOP}.cpp"
    verified = json.loads((MODE / "buffered/camera-buffered-result.json").read_text())["source_sha256"]
    if digest(harness) != verified[harness.name]:
        raise ValueError("camera replay harness differs from its verified source")
    sources = (*codec_sources(), harness, HERE / f"{TOP}.sv")
    tool = Path(shutil.which(verilator) or verilator).absolute()
    environment = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    md = work / "obj"
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule UNUSEDSIGNAL -file "*/av1_tile_range_writer.sv"\n')
    log = work / "build.log"
    with log.open("w") as output:
        result = subprocess.run([tool, "--cc", "--exe", "--build", "-j", "1", "--output-split", "10000",
                                 "--assert", "-Wall", "-Wno-PINCONNECTEMPTY", "--top-module", TOP, "--Mdir", md,
                                 f"-I{AV1 / 'quality'}", f"-I{AV1 / 'entropy'}", lint,
                                 *(path for path in sources if path.suffix != ".svh")],
                                env=environment(tool), stdout=output, stderr=subprocess.STDOUT)
    if result.returncode:
        raise SystemExit("\n".join(log.read_text().splitlines()[-40:]))
    return md / f"V{TOP}", (*sources, Path(__file__))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scaler_nv12", type=Path)
    parser.add_argument("camera_replay", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--frames", type=int, default=6)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    overlap = run_path(str(MODE / "overlap/test_av1_camera_overlap.py"))
    camera_receipt = args.camera_replay / "result.json"
    oracle = json.loads(camera_receipt.read_text())["closed_loop_camera"]
    if not 1 <= args.frames <= len(oracle["frames"]):
        parser.error("frame count must be covered by the Blackmagic reference replay")
    decoded = args.camera_replay / "libdav1d.i420"
    if digest(decoded) != oracle["decoders"]["libdav1d"]["i420_sha256"]:
        raise ValueError("reference decode digest differs from the camera replay")
    raw_source = sha256()
    with args.scaler_nv12.open("rb") as file:
        for frame in range(args.frames):
            content = file.read(FRAME_BYTES)
            if len(content) != FRAME_BYTES:
                raise ValueError("incomplete source pictures")
            raw_source.update(content)
            for tile in range(2):
                path = args.camera_replay / f"frame-{frame}-tile-{tile}.bin"
                if digest(path) != oracle["frames"][frame]["tiles"][tile]["tile_sha256"]:
                    raise ValueError("reference tile digest differs from the camera replay")
    work = args.output.resolve()
    work.mkdir(mode=0o700)
    model, sources = build(args.verilator, work)
    comparison = overlap["run"](model, args, decoded, "stall", work / "tiles.log")
    baseline = json.loads((MODE / "buffered/camera-buffered-result.json").read_text())["stall_comparison"]
    preceding = baseline["tiles"][:2 * args.frames]
    deltas = [current["encode_cycles"] + current["drain_cycles"] - old["encode_cycles"] - old["drain_cycles"]
              for current, old in zip(comparison["tiles"], preceding, strict=True)]
    report = {"scope": "Internal synchronous predictor borders and two-lane shared chroma live Blackmagic q120 tile",
              "physical_hardware": False, "fifo_capacity": 512, "frames": args.frames,
              "matched_transform_borders": args.frames * 6120, "matched_clipped_bottom_borders": args.frames * 180,
              "matched_visible_samples": args.frames * FRAME_BYTES,
              "matched_tile_bytes": sum(tile["matched_tile_bytes"] for tile in comparison["tiles"]),
              "source_nv12_prefix_sha256": raw_source.hexdigest(), "camera_receipt_sha256": digest(camera_receipt),
              "buffered_reference_receipt_sha256": digest(MODE / "buffered/camera-buffered-result.json"),
              "matched_tile_cycle_delta_min": min(deltas), "matched_tile_cycle_delta_max": max(deltas),
              "stall_comparison": comparison, "source_sha256": {path.name: digest(path) for path in sources}}
    result = json.dumps(report, indent=2) + "\n"
    (work / "result.json").write_text(result)
    print(result, end="")


if __name__ == "__main__":
    main()
