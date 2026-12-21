#!/usr/bin/env python3
"""Compare live q120 tile bytes and reconstruction against the decoded camera replay."""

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
TOP = "av1_dc_live_camera_tile"
FRAME_BYTES = 1920 * 1080 * 3 // 2


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def build(verilator, work):
    manifest = run_path(str(AV1 / "scan/prepare_arria10_fit.py"))
    source_list = (*manifest["SCAN_SOURCES"], *manifest["ENTROPY_SOURCES"],
                   "entropy/neighbors/av1_coeff_neighbors.sv", "entropy/av1_coeff_cdf.sv",
                   "entropy/av1_coeff_cdf_defaults.svh", "mode/av1_dc_mode_intervals.sv",
                   "mode/av1_dc_camera_tile_writer.sv", f"mode/live/{TOP}.sv")
    sources = (*(AV1 / source for source in source_list), HAWKEYE / manifest["WRITER"])
    environment = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    executable = Path(shutil.which(verilator) or verilator).absolute()
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule UNUSEDSIGNAL -file "*/av1_tile_range_writer.sv"\n')
    log = work / "build.log"
    harness = HERE / f"{TOP}_tb.cpp"
    md = work / "obj"
    with log.open("w") as logfile:
        cmd = [executable, "--cc", "--exe", "--build", "-j", "1", "--output-split", "10000",
               "-Wall", "-Wno-PINCONNECTEMPTY", "--top-module", TOP, "--Mdir", md,
               f"-I{AV1 / 'quality'}", f"-I{AV1 / 'entropy'}", lint,
               *(source for source in sources if source.suffix == ".sv"), harness]
        result = subprocess.run(cmd, env=environment(executable), stdout=logfile, stderr=subprocess.STDOUT)
    if result.returncode:
        raise SystemExit("\n".join(log.read_text().splitlines()[-40:]))
    return md / f"V{TOP}", (*sources, harness, Path(__file__))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scaler_nv12", type=Path, help="original Blackmagic P1 1920×1080 scaler capture")
    parser.add_argument("camera_replay", type=Path, help="private q120 OBU replay run with decoded frames and expected tiles")
    parser.add_argument("output", type=Path, help="new private scratch directory")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--frames", type=int, default=1)
    args = parser.parse_args()
    reference_receipt = args.camera_replay / "result.json"
    expected = json.loads(reference_receipt.read_text())["closed_loop_camera"]
    if not 1 <= args.frames <= len(expected["frames"]):
        parser.error("request complete frames within the camera replay")
    independent = args.camera_replay / "libdav1d.i420"
    if digest(independent) != expected["decoders"]["libdav1d"]["i420_sha256"]:
        raise ValueError("independent reconstruction does not match the replay receipt")
    for frame in range(args.frames):
        for tile, ref in enumerate(expected["frames"][frame]["tiles"]):
            path = args.camera_replay / f"frame-{frame}-tile-{tile}.bin"
            if digest(path) != ref["tile_sha256"]:
                raise ValueError("reference tile does not match the replay receipt")

    work = args.output.resolve()
    work.mkdir(mode=0o700)
    model, sources = build(args.verilator, work)
    process = subprocess.run([model, args.scaler_nv12, independent, args.camera_replay, str(args.frames)],
                             text=True, stdout=subprocess.PIPE, check=True)
    outputs = []
    for index, line in enumerate(process.stdout.splitlines()):
        values = list(map(int, line.split()))
        frame, tile = divmod(index, 2)
        if len(values) != 12 or values[:2] != [frame, tile]:
            raise ValueError("incomplete live tile log")
        keys = ("frame", "tile", "matched_tile_bytes", "encode_cycles", "drain_cycles", "matched_visible_samples",
                "recon_stall_cycles", "summary_stall_cycles", "byte_stall_cycles", "pixels_retired_first",
                "summary_retired_first", "cropped_bottom_opposite_signs")
        record = dict(zip(keys, values, strict=True))
        record["tile_sha256"] = expected["frames"][frame]["tiles"][tile]["tile_sha256"]
        outputs.append(record)
    if len(outputs) != 2 * args.frames or any(tile["matched_visible_samples"] != FRAME_BYTES // 2 for tile in outputs):
        raise ValueError("incomplete tiles or camera reconstruction")

    source = sha256()
    with args.scaler_nv12.open("rb") as capture:
        for _ in range(args.frames):
            source.update(capture.read(FRAME_BYTES))
    report = {"scope": "Live NV12 input through coefficient generation, fixed camera syntax and tile bytes",
              "physical_hardware": False, "input_supply": "Testbench-managed source samples and reconstructed predictor borders",
              "camera_replay_receipt_sha256": digest(reference_receipt),
              "source_nv12_prefix_sha256": source.hexdigest(), "frames": args.frames,
              "matched_visible_samples": sum(tile["matched_visible_samples"] for tile in outputs),
              "matched_tile_bytes": sum(tile["matched_tile_bytes"] for tile in outputs),
              "matched_transform_blocks": len(outputs) * 3060,
              "tiles": outputs, "compiled_sources_sha256": {path.name: digest(path) for path in sources}}
    serialized = json.dumps(report, indent=2) + "\n"
    (work / "result.json").write_text(serialized)
    print(serialized, end="")


if __name__ == "__main__":
    main()
