#!/usr/bin/env python3
"""Compare exact serial and overlapped AV1 camera tiles and measure stage latency."""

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
BOUNDARIES = (
    "border_to_last_input", "last_input_to_last_quantized", "quantized_to_last_reconstruction",
    "quantized_to_summary", "symbol_wait", "start_after_y",
)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def build(verilator, work, serial):
    manifest = run_path(str(AV1 / "scan/prepare_arria10_fit.py"))
    av1_sources = (*manifest["SCAN_SOURCES"], *manifest["ENTROPY_SOURCES"],
                   "entropy/neighbors/av1_coeff_neighbors.sv", "entropy/av1_coeff_cdf.sv",
                   "entropy/av1_coeff_cdf_defaults.svh", "mode/av1_dc_mode_intervals.sv",
                   "mode/av1_dc_camera_tile_writer.sv", "mode/live/av1_dc_live_camera_tile.sv")
    sources = (*(AV1 / name for name in av1_sources), HAWKEYE / manifest["WRITER"],
               HERE / "av1_camera_overlap_plane.sv", HERE / "av1_camera_overlap_tile.sv",
               HERE / f"{TOP}.sv", HERE / f"{TOP}.cpp")
    tool = Path(shutil.which(verilator) or verilator).absolute()
    environment = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    md = work / ("serial" if serial else "overlap")
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule UNUSEDSIGNAL -file "*/av1_tile_range_writer.sv"\n')
    log = work / f"build-{md.name}.log"
    with log.open("w") as output:
        result = subprocess.run([tool, "--cc", "--exe", "--build", "-j", "1", "--output-split", "10000",
                                 "-Wall", "-Wno-PINCONNECTEMPTY", "--top-module", TOP, "--Mdir", md,
                                 f"-GSERIAL={int(serial)}", f"-I{AV1 / 'quality'}", f"-I{AV1 / 'entropy'}",
                                 lint, *(path for path in sources if path.suffix != ".svh")],
                                env=environment(tool), stdout=output, stderr=subprocess.STDOUT)
    if result.returncode:
        raise SystemExit("\n".join(log.read_text().splitlines()[-40:]))
    return md / f"V{TOP}", (*sources, Path(__file__))


def run(model, args, decoded, mode, log):
    report = []
    with log.open("w") as output:
        subprocess.run([model, args.scaler_nv12, decoded, args.camera_replay, str(args.frames), mode],
                       stdout=output, check=True)
    for index, line in enumerate(log.read_text().splitlines()):
        numbers = list(map(int, line.split()))
        frame, tile, size, encode, drain, *cycles = numbers
        if (frame, tile) != divmod(index, 2) or len(cycles) != 3 * len(BOUNDARIES):
            raise ValueError(f"unexpected {mode} tile results")
        planes = [dict(zip(BOUNDARIES, cycles[start:start + len(BOUNDARIES)], strict=True))
                  for start in range(0, len(cycles), len(BOUNDARIES))]
        report.append({"frame": frame, "tile": tile, "matched_tile_bytes": size,
                       "encode_cycles": encode, "drain_cycles": drain, "plane_stage_cycle_sums": planes})
    if len(report) != 2 * args.frames:
        raise ValueError(f"incomplete {mode} tiles")
    return {"tiles": report, "worst_tile_cycles": max(row["encode_cycles"] + row["drain_cycles"] for row in report)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scaler_nv12", type=Path)
    parser.add_argument("camera_replay", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--frames", type=int, default=1)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    source = sha256()
    receipt = args.camera_replay / "result.json"
    oracle = json.loads(receipt.read_text())["closed_loop_camera"]
    if not 1 <= args.frames <= len(oracle["frames"]):
        parser.error("frame count must be covered by the independent camera replay")
    decoded = args.camera_replay / "libdav1d.i420"
    if digest(decoded) != oracle["decoders"]["libdav1d"]["i420_sha256"]:
        raise ValueError("reference decode digest differs from the camera replay")
    with args.scaler_nv12.open("rb") as pixels:
        for frame in range(args.frames):
            picture = pixels.read(FRAME_BYTES)
            if len(picture) != FRAME_BYTES:
                raise ValueError("incomplete source pictures")
            source.update(picture)
            for tile in range(2):
                path = args.camera_replay / f"frame-{frame}-tile-{tile}.bin"
                if digest(path) != oracle["frames"][frame]["tiles"][tile]["tile_sha256"]:
                    raise ValueError("reference tile digest differs from the camera replay")
    work = args.output.resolve()
    work.mkdir(mode=0o700)
    report = {"scope": "Verilator cycle comparison from live Blackmagic q120 NV12 through exact tiles",
              "physical_hardware": False, "frames_per_run": args.frames, "tiles_per_run": 2 * args.frames,
              "compared_visible_samples_per_run": args.frames * FRAME_BYTES,
              "scaler_nv12_prefix_sha256": source.hexdigest(), "camera_receipt_sha256": digest(receipt)}
    for design in ("serial", "overlap"):
        model, sources = build(args.verilator, work, design == "serial")
        report[design] = {mode: run(model, args, decoded, mode, work / f"{design}-{mode}.log")
                          for mode in ("ready", "stall")}
    report["source_sha256"] = {path.name: digest(path) for path in sources}
    content = json.dumps(report, indent=2) + "\n"
    (work / "result.json").write_text(content)
    print(content, end="")


if __name__ == "__main__":
    main()
