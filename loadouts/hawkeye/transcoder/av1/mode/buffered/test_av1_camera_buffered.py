#!/usr/bin/env python3
"""Verify shared-chroma buffering on exact Blackmagic camera tiles."""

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
BUFFERED_RTL = ("av1_camera_symbol_fifo.sv", "av1_camera_shared_chroma.sv", "av1_camera_buffered_tile.sv")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def codec_sources():
    manifest = run_path(str(AV1 / "scan/prepare_arria10_fit.py"))
    names = (*manifest["SCAN_SOURCES"], *manifest["ENTROPY_SOURCES"], "entropy/neighbors/av1_coeff_neighbors.sv",
             "entropy/av1_coeff_cdf.sv", "entropy/av1_coeff_cdf_defaults.svh", "mode/av1_dc_mode_intervals.sv",
             "mode/av1_dc_camera_tile_writer.sv", "mode/overlap/av1_camera_overlap_plane.sv")
    return (*(AV1 / name for name in names), HAWKEYE / manifest["WRITER"],
            *(HERE / name for name in BUFFERED_RTL))


def build(verilator, work, depth):
    sources = (*codec_sources(), HERE / f"{TOP}.sv", MODE / "overlap" / f"{TOP}.cpp")
    overlap = json.loads((MODE / "overlap/camera-overlap-result.json").read_text())["source_sha256"]
    for path in sources:
        if path.parent != HERE and digest(path) != overlap.get(path.name):
            raise ValueError(f"{path.name} differs from the verified overlap codec")
    tool = Path(shutil.which(verilator) or verilator).absolute()
    environment = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    md = work / "obj"
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule UNUSEDSIGNAL -file "*/av1_tile_range_writer.sv"\n')
    log = work / "build.log"
    with log.open("w") as output:
        result = subprocess.run([tool, "--cc", "--exe", "--build", "-j", "1", "--output-split", "10000",
                                 "-Wall", "-Wno-PINCONNECTEMPTY", "--top-module", TOP, "--Mdir", md,
                                 f"-GFIFO_CAPACITY={depth}", f"-I{AV1 / 'quality'}", f"-I{AV1 / 'entropy'}",
                                 lint, *(path for path in sources if path.suffix != ".svh")],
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
    parser.add_argument("--fifo-capacity", type=int, default=512)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if args.fifo_capacity < 2 or args.fifo_capacity & (args.fifo_capacity - 1):
        parser.error("FIFO depth must be a power of two greater than one")
    overlap = run_path(str(MODE / "overlap/test_av1_camera_overlap.py"))
    camera_receipt = args.camera_replay / "result.json"
    oracle = json.loads(camera_receipt.read_text())["closed_loop_camera"]
    if not 1 <= args.frames <= len(oracle["frames"]):
        parser.error("frame count must be covered by the Blackmagic reference replay")
    decoded = args.camera_replay / "libdav1d.i420"
    if digest(decoded) != oracle["decoders"]["libdav1d"]["i420_sha256"]:
        raise ValueError("reference decoder output digest differs from the camera replay")
    raw_source = sha256()
    with args.scaler_nv12.open("rb") as file:
        for frame in range(args.frames):
            content = file.read(FRAME_BYTES)
            if len(content) != FRAME_BYTES:
                raise ValueError("incomplete source frames")
            raw_source.update(content)
            for tile in range(2):
                path = args.camera_replay / f"frame-{frame}-tile-{tile}.bin"
                if digest(path) != oracle["frames"][frame]["tiles"][tile]["tile_sha256"]:
                    raise ValueError("reference tile digest differs from the camera replay")
    work = args.output.resolve()
    work.mkdir(mode=0o700)
    model, sources = build(args.verilator, work, args.fifo_capacity)
    comparison = overlap["run"](model, args, decoded, "stall", work / "tiles.log")
    stalls = sum(plane["symbol_wait"] for tile in comparison["tiles"] for plane in tile["plane_stage_cycle_sums"][1:])
    report = {"scope": "One luma engine and one buffered chroma engine on the original Blackmagic P1 NV12 source",
              "physical_hardware": False, "fifo_capacity": args.fifo_capacity, "frames": args.frames,
              "matched_visible_samples": args.frames * FRAME_BYTES,
              "matched_tile_bytes": sum(tile["matched_tile_bytes"] for tile in comparison["tiles"]),
              "source_nv12_prefix_sha256": raw_source.hexdigest(), "camera_receipt_sha256": digest(camera_receipt),
              "chroma_fifo_backpressure_cycles": stalls, "stall_comparison": comparison,
              "source_sha256": {path.name: digest(path) for path in sources}}
    result = json.dumps(report, indent=2) + "\n"
    (work / "result.json").write_text(result)
    print(result, end="")


if __name__ == "__main__":
    main()
