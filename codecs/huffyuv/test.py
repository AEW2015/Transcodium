"""Verify 8-bit HuffYUV RTL against a stock decoder and measure resource and cycle costs."""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "streaming"), str(ROOT / "benchmarks" / "streaming")]
from avi_fixture import avi
from benchmark import frame_budget, mapped_area, model_version
from test import build_model, verilator_command


TOP = "huffyuv_yuv422_encoder"
SOURCES = (f"{TOP}.sv", f"{TOP}_tb.cpp", "test.py")
PRIMITIVES = tuple(ROOT / "codecs" / "primitives" / name
                   for name in ("delta_huffman4.sv", "msb_word_packer.sv"))
CLOCKS = (100, 200)


def table_bytes(short_deltas):
    if not short_deltas:
        return bytes((8, 255, 0x28))
    # Lengths in symbol order: 1, 3, 9, 9, [10 × 250], 9, 3.
    return bytes((0x21, 0x23, 0x49, 10, 250, 0x29, 0x23))


def simulate(args, directory, short_deltas):
    directory.mkdir()
    model = build_model(args, TOP, [*PRIMITIVES, *(HERE / name for name in SOURCES[:2])], directory,
                        (f"-GSHORT_DELTAS={int(short_deltas)}",))
    data = subprocess.check_output([str(model), str(directory), "quick" if args.quick else "full"], text=True)
    groups = {}
    for raw in csv.DictReader(io.StringIO(data)):
        fixture = raw.pop("fixture")
        label = "sequence" if fixture.startswith("sequence_") else fixture
        groups.setdefault(label, []).append({"fixture": fixture, **{key: int(value) for key, value in raw.items()}})
    results = []
    for label, cases in groups.items():
        width, height = cases[0]["width"], cases[0]["height"]
        if any((case["width"], case["height"]) != (width, height) for case in cases):
            raise ValueError("geometry changed mid-sequence")
        pixels = [(directory / f"{case['fixture']}.yuyv").read_bytes() for case in cases]
        packets = [(directory / f"{case['fixture']}.hfy").read_bytes() for case in cases]
        for case, pixel, packet in zip(cases, pixels, packets, strict=True):
            if len(pixel) != width * height * 2 or len(packet) != case["encoded_bytes"] or len(packet) % 4:
                raise ValueError(f"{case['fixture']}: size mismatch")
        path = directory / f"{label}.avi"
        extra = bytes((0, 16, 0x20, 0)) + table_bytes(short_deltas) * 3
        avi(path, packets, width, height, b"HFYU", extra)
        decoded = subprocess.check_output([args.ffmpeg, "-nostdin", "-v", "error", "-xerror", "-i", str(path),
                                           "-an", "-threads:v", "1", "-c:v", "rawvideo", "-pix_fmt", "yuyv422",
                                           "-fps_mode", "passthrough", "-f", "rawvideo", "-"])
        if decoded != b"".join(pixels):
            raise ValueError(f"{label}: decoded HuffYUV samples or frame count differ from source")
        extent = width * height * 2
        for index, (case, pixel, packet) in enumerate(zip(cases, pixels, packets, strict=True)):
            cases[index] = {**case, "reference_sha256": hashlib.sha256(pixel).hexdigest(),
                            "decoded_sha256": hashlib.sha256(decoded[index*extent:(index+1)*extent]).hexdigest(),
                            "packet_sha256": hashlib.sha256(packet).hexdigest(), "psnr_db": "+inf",
                            "sample_mismatches": 0, "bits_per_pixel": round(8 * len(packet) / (width * height), 6),
                            **frame_budget(1, case["cycles"], case["cycles"], CLOCKS)}
        total = sum(case["cycles"] for case in cases)
        results.append({"sequence": label, "frames": cases, "total_cycles": total,
                        **frame_budget(len(cases), total, max(case["cycles"] for case in cases), CLOCKS)})
    if sum(len(result["frames"]) for result in results) != (6 if args.quick else 9):
        raise ValueError("HuffYUV regression did not verify every fixture")
    return results


def synthesize(args, directory, short_deltas):
    directory.mkdir()
    rtl_sources = [*PRIMITIVES, HERE / SOURCES[0]]
    for path in rtl_sources:
        shutil.copyfile(path, directory / path.name)
    flow = ("read_verilog -sv " + " ".join(path.name for path in rtl_sources) + "\n"
            f"hierarchy -check -top {TOP} -chparam SHORT_DELTAS {int(short_deltas)}\n"
            f"synth -flatten -top {TOP} -noabc\ncheck -assert\ndesign -save gates\n"
            "abc -lut 4\ncheck -assert\nwrite_json lut4.json\n"
            "design -load gates\nabc -lut 6\ncheck -assert\nscc -expect 0\nwrite_json lut6.json\n")
    (directory / "flow.ys").write_text(flow, encoding="ascii")
    subprocess.run([args.yosys, "-Q", "-q", "-s", "flow.ys"], cwd=directory, check=True)
    return {"lut4": mapped_area(directory / "lut4.json", TOP), "lut6": mapped_area(directory / "lut6.json", TOP)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--bash", default="bash", help="MSYS2 Bash on Windows")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--yosys", help="optional Yosys or yowasp-yosys executable")
    parser.add_argument("--quick", action="store_true", help="omit full-HD fixtures")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    tools = {"verilator": model_version(verilator_command(args, "--version")),
             "ffmpeg": model_version([args.ffmpeg, "-version"])}
    if args.yosys:
        tools["yosys"] = model_version([args.yosys, "-V"])
    results = []
    with tempfile.TemporaryDirectory(prefix="transcodium-huffyuv-") as temp:
        root = Path(temp)
        for short in (False, True):
            result = {"short_delta_table": short, "table_rle_hex": table_bytes(short).hex(),
                      "simulation": simulate(args, root / f"sim-{int(short)}", short)}
            if args.yosys:
                result["generic_synthesis"] = synthesize(args, root / f"synth-{int(short)}", short)
            results.append(result)
    report = {"schema_version": 1, "profile": "HuffYUV v2 left, progressive YUV 4:2:2 8-bit",
              "clock_scenarios_mhz": CLOCKS, "tools": tools, "configurations": results,
              "source_sha256": {name: hashlib.sha256((HERE / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                                for name in (*SOURCES, "../../benchmarks/streaming/avi_fixture.py",
                                             *(f"../primitives/{path.name}" for path in PRIMITIVES))}}
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"{sum(len(item['frames']) for result in results for item in result['simulation'])} exact HuffYUV frames")


if __name__ == "__main__":
    main()
