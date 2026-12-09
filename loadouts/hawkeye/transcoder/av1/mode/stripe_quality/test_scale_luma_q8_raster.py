#!/usr/bin/env python3
"""Compare the isolated packed RTL raster schedule with the portable Q8 filter."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess


HERE = Path(__file__).resolve().parent
FRAMES = 3
TOP = "scale_luma_q8_raster_tb"
SOURCES = ("scale_luma_q8_lanes.sv", "scale_luma_q8_raster.sv", f"{TOP}.sv", "scale_luma_q8.c")


def pixels(width, height, phase):
    return bytes((x * (45 + phase * 2) + y * (61 + phase * 5) + (x ^ (y * (phase + 1))) * 9) & 255
                 for y in range(height) for x in range(width))


def box(source, width, height):
    scaled = bytearray()
    for y in range(0, height, 2):
        for x in range(0, width, 2):
            at = y * width + x
            total = source[at] + source[at + 1] + source[at + width] + source[at + width + 1]
            scaled.append((total + 2) // 4)
    return scaled


def hex_file(path, payload):
    path.write_text(''.join(f'{byte:02x}\n' for byte in payload))


def prepare(width, height, output, cc):
    original = (HERE / SOURCES[3]).read_text()
    geometry = "Width = 3840, Height = 2160"
    if original.count(geometry) != 1:
        raise ValueError("the portable C filter geometry anchor has changed")
    comparator = output / "model.c"
    comparator.write_text(original.replace(geometry, f"Width = {width}, Height = {height}"))
    executable = output / "model"
    subprocess.run([cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", comparator, "-o", executable], check=True)

    planar, original_y, scaled_box = bytearray(), bytearray(), bytearray()
    for phase in range(FRAMES):
        y = pixels(width, height, phase)
        u = pixels(width // 2, height // 2, phase + FRAMES)
        v = pixels(width // 2, height // 2, phase + 2 * FRAMES)
        planar.extend(y + u + v)
        original_y.extend(y)
        scaled_box.extend(box(y, width, height))
        scaled_box.extend(byte for pair in zip(box(u, width // 2, height // 2),
                                              box(v, width // 2, height // 2), strict=True) for byte in pair)
    reference = output / "box.nv12"
    reference.write_bytes(scaled_box)
    with (output / "model.log").open('wb') as log:
        compared = subprocess.run([executable, reference, str(FRAMES)], input=planar,
                                  stdout=subprocess.PIPE, stderr=log, check=True).stdout
    if len(compared) != len(scaled_box):
        raise ValueError("C geometry produced a different number of scaler pixels")
    y_bytes = width * height // 4
    frame_bytes = 3 * y_bytes // 2
    expected = b''.join(compared[offset:offset + y_bytes] for offset in range(0, len(compared), frame_bytes))
    source_path, expected_path = output / "source.hex", output / "expected.hex"
    hex_file(source_path, original_y)
    hex_file(expected_path, expected)
    return source_path, expected_path, bytes(original_y), expected


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--width", type=int, default=32)
    parser.add_argument("--height", type=int, default=24)
    parser.add_argument("--cc", default="cc")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if args.width < 16 or args.width % 16 or args.height < 4 or args.height % 4:
        parser.error("test width must be a positive multiple of 16 and height a positive multiple of 4")
    args.output.mkdir()
    source, expected, original_y, expected_y = prepare(args.width, args.height, args.output, args.cc)
    helper = run_path(str(HERE.parents[3] / "tests/hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](args.verilator)
    env = helper["verilator_environment"](tool)
    obj = args.output / "obj"
    command = [tool, "--binary", "--timing", "--assert", "-j", "1", "--timescale-override", "1ns/1ps",
               "--top-module", TOP, "--Mdir", obj, f"-GWIDTH={args.width}", f"-GHEIGHT={args.height}",
               *(HERE / name for name in SOURCES[:3])]
    with (args.output / "build.log").open('wb') as log:
        subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
    trace_path = args.output / "run.log"
    with trace_path.open('wb') as log:
        subprocess.run([obj / f"V{TOP}", f"+source={source}", f"+expected={expected}"],
                       cwd=args.output, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=30)
    trace = trace_path.read_text()
    rows = re.findall(r'^LUMA_Q8_RASTER_PASS (.+)$', trace, re.M)
    checks = [{key: int(value) for key, value in re.findall(r'(\w+)=(\d+)', row)} for row in rows]
    checks.sort(key=lambda row: row["lanes"])
    if ([row["lanes"] for row in checks] != [4, 8] or any(row["frames"] != FRAMES or
            row["outputs"] != len(expected_y) or not row["reset_full"] for row in checks)):
        raise ValueError("the complete raster and reset coverage did not pass on both widths")
    proof = {"scope": "isolated packed two-pass RTL luma schedule against C-scaled complete frames",
             "physical_hardware": False, "input_geometry": [args.width, args.height], "frames": FRAMES,
             "input_luma_sha256": sha256(original_y).hexdigest(), "expected_luma_sha256": sha256(expected_y).hexdigest(),
             "source_sha256": {name: sha256((HERE / name).read_bytes()).hexdigest() for name in SOURCES},
             "coverage": checks}
    (args.output / "result.json").write_text(json.dumps(proof, indent=2) + '\n')
    print(args.output / "result.json")


if __name__ == "__main__":
    main()
