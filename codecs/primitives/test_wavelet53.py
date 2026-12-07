"""Prove the 5/3 lifting RTL against integer software and measure its cycles and area."""

import argparse
from array import array
import csv
import hashlib
import io
from itertools import chain, zip_longest
import json
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "streaming"))
from benchmark import frame_budget, mapped_area, model_version
from test import build_model, verilator_command


TOP = "wavelet53_lift"
RTL = f"{TOP}.sv"
TB = f"{TOP}_tb.cpp"
CLOCKS = (100, 200)


def analysis(line):
    """Interleave low and high coefficients for an origin-zero symmetric line."""
    even, odd = line[::2], line[1::2]
    if not odd:
        return list(even)
    detail = [value - (even[k] + even[min(k + 1, len(even) - 1)]) // 2
              for k, value in enumerate(odd)]
    low = [value + (detail[max(0, k - 1)] + detail[min(k, len(detail) - 1)] + 2) // 4
           for k, value in enumerate(even)]
    return [value for pair in zip_longest(low, detail) for value in pair if value is not None]


def serialized(lines):
    data = array("h", chain.from_iterable(lines))
    if sys.byteorder == "big":
        data.byteswap()
    return data.tobytes()


def read_lines(path, width):
    data = array("h")
    data.frombytes(path.read_bytes())
    if sys.byteorder == "big":
        data.byteswap()
    return [list(data[row:row + width]) for row in range(0, len(data), width)]


def make_source(width, height, bits, seed, random_samples):
    middle = 1 << (bits - 1)
    rng = random.Random(seed)
    if random_samples:
        return [[rng.randrange(-middle, middle) for _ in range(width)] for _ in range(height)]
    return [[(3*x + 7*y + 17*(x // 41) + seed) % (2*middle) - middle for x in range(width)]
            for y in range(height)]


def prepare(directory, cases):
    directory.mkdir()
    with (directory / "manifest.txt").open("w", encoding="ascii") as manifest:
        for name, source, _, stalls in cases:
            manifest.write(f"{name} {len(source[0])} {len(source)} {int(stalls)}\n")
            (directory / f"{name}.in").write_bytes(serialized(source))


def replay(model, directory, cases, bits):
    prepare(directory, cases)
    text = subprocess.check_output([str(model), str(directory), str(bits + 2)], text=True)
    rows = {}
    for raw, (fixture, source, expected, _) in zip(csv.DictReader(io.StringIO(text)), cases, strict=True):
        if raw.pop("fixture") != fixture:
            raise ValueError("out of order wavelet fixture")
        row = {key: int(value) for key, value in raw.items()}
        output = (directory / f"{fixture}.out").read_bytes()
        reference = serialized(expected)
        if output != reference:
            if len(output) != len(reference):
                raise ValueError(f"{fixture}: output sample count mismatch")
            first = next(i for i in range(0, len(reference), 2) if output[i:i+2] != reference[i:i+2])
            expected_value = int.from_bytes(reference[first:first+2], "little", signed=True)
            actual = int.from_bytes(output[first:first+2], "little", signed=True)
            raise ValueError(f"{fixture}: sample {first // 2} was {actual}, expected {expected_value}")
        sample_count = row["line_samples"] * row["lines"]
        rows[fixture] = {**row, "samples": sample_count, "sample_mismatches": 0,
                         "input_sha256": hashlib.sha256(serialized(source)).hexdigest(),
                         "output_sha256": hashlib.sha256(output).hexdigest(),
                         "samples_per_cycle": round(sample_count / row["cycles"], 6),
                         **frame_budget(1, row["cycles"], row["cycles"], CLOCKS)}
    return rows


def synthesize(args, directory, bits, inverse):
    directory.mkdir()
    shutil.copyfile(HERE / RTL, directory / RTL)
    flow = (f"read_verilog -sv {RTL}\n"
            f"hierarchy -check -top {TOP} -chparam SAMPLE_BITS {bits} -chparam INVERSE {int(inverse)}\n"
            f"synth -top {TOP} -noabc\ncheck -assert\ndesign -save gates\n"
            "abc -lut 4\ncheck -assert\nwrite_json lut4.json\n"
            "design -load gates\nabc -lut 6\ncheck -assert\nscc -expect 0\nwrite_json lut6.json\n")
    (directory / "flow.ys").write_text(flow, encoding="ascii")
    subprocess.run([args.yosys, "-Q", "-q", "-s", "flow.ys"], cwd=directory, check=True)
    return {"lut4": mapped_area(directory / "lut4.json", TOP), "lut6": mapped_area(directory / "lut6.json", TOP)}


def measure(args, directory, bits):
    small = [("singleton", 1, 17), ("pair", 2, 31), ("odd_three", 3, 13), ("odd_seven", 7, 19),
             ("odd_tile", 61, 43), ("wide_line", 8192, 5), ("max_line", 65535, 1)]
    raster = [("hd_luma", 1920, 1080), ("hd_422_chroma", 960, 1080), ("odd_stalled_crop", 1919, 257)]
    forward, inverse = [], []
    for index, (name, width, height) in enumerate(small + ([] if args.quick or bits != 10 else raster)):
        source = make_source(width, height, bits, 55 + index, name != "hd_luma")
        expected = [analysis(line) for line in source]
        stalled = name != "hd_luma" and name != "hd_422_chroma"
        forward.append((name, source, expected, stalled))
        inverse.append((name, expected, source, stalled))

    _, tile, horizontal, _ = next(row for row in forward if row[0] == "odd_tile")
    columns = list(zip(*horizontal))
    transformed_columns = [analysis(line) for line in columns]

    directions, models = [], []
    for reverse, cases in ((False, forward), (True, inverse)):
        name = "inverse" if reverse else "forward"
        model_dir = directory / f"{name}-build"
        model_dir.mkdir(parents=True)
        model = build_model(args, TOP, [HERE / RTL, HERE / TB], model_dir,
                            (f"-GSAMPLE_BITS={bits}", f"-GINVERSE={int(reverse)}"))
        row = {"direction": name, "simulation": replay(model, directory / f"{name}-replay", cases, bits)}
        if args.yosys:
            row["generic_synthesis"] = synthesize(args, directory / f"{name}-synth", bits, reverse)
        directions.append(row)
        models.append(model)

    # Connect the actual coefficient files between the four RTL passes.
    # Transpose runs in the harness and is excluded from the measured cycles.
    tile_width, tile_height = len(tile[0]), len(tile)
    forward_result = directions[0]["simulation"]["odd_tile"]
    horizontal_actual = read_lines(directory / "forward-replay/odd_tile.out", tile_width)
    vertical_forward = directory / "vertical-forward"
    step2 = replay(models[0], vertical_forward,
                   [("tile", list(zip(*horizontal_actual)), transformed_columns, True)], bits)["tile"]
    vertical_actual = read_lines(vertical_forward / "tile.out", tile_height)
    vertical_inverse = directory / "vertical-inverse"
    step3 = replay(models[1], vertical_inverse, [("tile", vertical_actual, columns, True)], bits)["tile"]
    restored_columns = read_lines(vertical_inverse / "tile.out", tile_height)
    step4 = replay(models[1], directory / "horizontal-inverse",
                   [("tile", list(zip(*restored_columns)), tile, True)], bits)["tile"]
    return {"input_sample_bits": bits, "coefficient_bits": bits + 2, "directions": directions,
            "separable_2d_tile": {"size": [tile_width, tile_height], "external_transpose": True,
                                  "pass_cycles": [row["cycles"] for row in (forward_result, step2, step3, step4)],
                                  "coefficient_sha256_column_order": step2["output_sha256"],
                                  "source_sha256": forward_result["input_sha256"],
                                  "restored_sha256": step4["output_sha256"]}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--bash", default="bash", help="MSYS2 Bash on Windows")
    parser.add_argument("--yosys", help="optional Yosys or yowasp-yosys executable")
    parser.add_argument("--quick", action="store_true", help="omit the large raster fixtures")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    tools = {"verilator": model_version(verilator_command(args, "--version"))}
    if args.yosys:
        tools["yosys"] = model_version([args.yosys, "-V"])
    with tempfile.TemporaryDirectory(prefix="transcodium-wavelet53-") as temp:
        configurations = [measure(args, Path(temp) / str(bits), bits) for bits in (10, 12)]
    report = {"schema_version": 1, "boundary": "origin-zero symmetric reversible 5/3 line lifting",
              "clock_scenarios_mhz": CLOCKS, "tools": tools, "configurations": configurations,
              "source_sha256": {name: hashlib.sha256((HERE / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                                for name in (RTL, TB, Path(__file__).name)}}
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print("forward and inverse 5/3 RTL matched all integer reference samples")


if __name__ == "__main__":
    main()
