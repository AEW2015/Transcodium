#!/usr/bin/env python3
"""Score the full original Blackmagic luma picture through native ProRes and Q8 RTL."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import subprocess

from test_prores_luma_column_raster import CLIP_SHA, FIRST_PACKET_SHA, HERE, NATIVE_SOURCES, camera_frame, digest, simulation


TOP = "prores_q8_luma_replay"
FILTER = ("prores_luma_column_raster.sv", "scale_luma_q8_lanes.sv", "scale_luma_q8_raster.sv", f"{TOP}.sv")
ORDER = HERE / "prores-luma-column-raster-result.json"


def main():
    parser = ArgumentParser(description=__doc__)
    local_path = lambda value: Path(value).resolve()
    parser.add_argument("output", type=local_path)
    parser.add_argument("native_project", type=local_path)
    parser.add_argument("clip", type=local_path)
    parser.add_argument("--cc", default="cc")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    native = [args.native_project / "codec-rtl" / f"{name}.sv" for name in NATIVE_SOURCES]
    audit = json.loads(ORDER.read_text())["original_decoder_port"]
    if {name.name: digest(name) for name in native} != audit["source_sha256"]:
        raise ValueError("native decoder and normalization sources differ from the original coordinate audit")
    args.output.mkdir(mode=0o700)
    helpers = run_path(str(HERE.parents[3] / "tests/hevc-native-replay/replay.py"))
    verilator = helpers["resolve_tool"](args.verilator)
    environment = helpers["verilator_environment"](verilator)
    packet, stock = camera_frame(args.output, args.clip, args.ffmpeg)
    if digest(stock) != audit["stock_picture_sha256"]:
        raise ValueError("stock first-picture decode differs from the pinned normalized audit")
    oracle_source = HERE / "prores_q8_luma_oracle.c"
    oracle_exe, reference = args.output / "fixed-point-oracle", args.output / "private-reference.yuv"
    subprocess.run([args.cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", oracle_source, "-o", oracle_exe], check=True)
    subprocess.run([oracle_exe, stock, reference], check=True, timeout=60)
    bench = HERE / f"{TOP}_tb.cpp"
    rtl = (*native[:-1], *(HERE / name for name in FILTER))
    tested = simulation(args.output / "rtl", verilator, environment, TOP, (*rtl, bench), "PRORES_Q8_LUMA_FRAME_EXACT",
                        packet, reference, cases=4)
    controls, differences = {}, {}
    for index, label in enumerate(("ready", "periodic_stalls")):
        box, q8 = tested[2 * index:2 * index + 2]
        if [box["q8"], q8["q8"], box["stalled"], q8["stalled"]] != [0, 1, index, index]:
            raise ValueError("unexpected output for the matched sink comparison")
        controls[label] = {"box": box, "q8": q8}
        differences[label] = {key: q8[key] - box[key] for key in ("clocks", "first_luma", "last_luma", "reads")}
    result = {"scope": "Standalone native four-worker ProRes decode through joined Q8 raster luma and box chroma",
              "physical": False, "clip_sha256": CLIP_SHA, "first_packet_sha256": FIRST_PACKET_SHA,
              "coordinate_receipt_sha256": digest(ORDER), "stock_first_picture_sha256": digest(stock),
              "fixed_point_reference_sha256": digest(reference), "rtl_sha256": {name.name: digest(name) for name in rtl},
              "oracle_sha256": {name.name: digest(name) for name in (oracle_source, HERE / "scale_luma_q8.c")},
              "testbench_sha256": digest(bench), "coverage": controls, "q8_minus_box": differences}
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
