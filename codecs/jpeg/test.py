"""Verify the grayscale JPEG and MJPEG prototype with stock FFmpeg."""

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
from types import SimpleNamespace


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "streaming"), str(ROOT / "benchmarks" / "streaming")]
from benchmark import frame_budget, mapped_area, model_version
from codec_controls import Profile, check, ffmpeg, score
from test import build_model, verilator_command


TOP = "jpeg_gray_encoder"
SOURCES = ("jpeg_entropy_bytes.sv", "jpeg_dct8x8.sv", f"{TOP}.sv")
CLOCK_MHZ = (100, 200)


def simulate(args, directory, macs):
    directory.mkdir()
    executable = build_model(args, TOP, [*(HERE / source for source in SOURCES),
                                         HERE / f"{TOP}_tb.cpp"], directory,
                             (f"-GMAC_LANES={macs}",))
    lines = subprocess.check_output([str(executable), str(directory),
                                     "quick" if args.quick else "full"], text=True)
    observed = {}
    for source in csv.DictReader(io.StringIO(lines)):
        name = source.pop("fixture")
        observed.setdefault(name, []).append({key: int(value) for key, value in source.items()})
    if len(observed) != (7 if args.quick else 8):
        raise ValueError("incomplete JPEG regression")
    result = {}
    for name, rows in observed.items():
        frame_count = len(rows)
        expected = 3 if name == "mjpeg" else 1
        if frame_count != expected or any(row["frame"] != index for index, row in enumerate(rows)):
            raise ValueError(f"{name}: wrong number or order of encoded frames")
        first = rows[0]
        width, height = first["width"], first["height"]
        encoded = directory / f"{name}.mjpg"
        raw = directory / f"{name}.gray"
        decoded = directory / f"{name}-decoded.gray"
        check(ffmpeg(args.ffmpeg) + ["-f", "mjpeg", "-i", str(encoded), "-an",
                                    "-pix_fmt", "gray", "-threads:v", "1",
                                    "-fps_mode", "passthrough", "-c:v", "rawvideo",
                                    "-f", "rawvideo", str(decoded)])
        before, after = raw.read_bytes(), decoded.read_bytes()
        if len(before) != width * height * frame_count or len(after) != len(before):
            raise ValueError(f"{name}: decoded size or frame count mismatch")
        encoded_bytes = sum(row["encoded_bytes"] for row in rows)
        if encoded_bytes != encoded.stat().st_size:
            raise ValueError(f"{name}: compressed byte count mismatch")
        codec = Profile(name, "mjpeg", "gray", size=(width, height))
        metrics = score(SimpleNamespace(ffmpeg=args.ffmpeg, frames=frame_count),
                        codec, raw, decoded, directory, before == after)
        if metrics["psnr_db_pooled"] != "+inf" and metrics["psnr_db_pooled"] < 25:
            raise ValueError(f"{name}: decoded quality regressed: {metrics}")
        if name == "flat" and max(abs(a - b) for a, b in zip(before, after)) > 1:
            raise ValueError("constant input did not remain constant to one level")
        cycles = sum(row["cycles"] for row in rows)
        worst = max(row["cycles"] for row in rows)
        result[name] = {"size": [width, height], "frames": rows,
                        "jpeg_sha256": hashlib.sha256(encoded.read_bytes()).hexdigest(),
                        "source_sha256": hashlib.sha256(before).hexdigest(),
                        "decoded_sha256": hashlib.sha256(after).hexdigest(),
                        "qual": metrics,
                        "file_bitrate_bps_at_30_fps": encoded_bytes * 8 * 30 / frame_count,
                        **frame_budget(frame_count, cycles, worst, CLOCK_MHZ)}
    for key in ("tone_q8", "tone_q32"):
        if result[key]["frames"][0]["encoded_bytes"] >= result["tone_q1"]["frames"][0]["encoded_bytes"]:
            raise ValueError(f"{key}: expected a smaller codestream than tone_q1")
    return result


def synthesize(args, directory, macs):
    directory.mkdir()
    for source in SOURCES:
        shutil.copyfile(HERE / source, directory / source)
    flow = ("read_verilog -sv " + " ".join(SOURCES) + "\n"
            f"chparam -set MAC_LANES {macs} {TOP}\nhierarchy -check -top {TOP}\n"
            "proc\nopt\nmemory_collect\nwrite_json logical.json\n"
            f"synth -top {TOP} -flatten -noabc\ncheck -assert\ndesign -save gates\n"
            "abc -lut 4\ncheck -assert\nwrite_json lut4.json\n"
            "design -load gates\nabc -lut 6\ncheck -assert\nwrite_json lut6.json\n")
    (directory / "flow.ys").write_text(flow, encoding="ascii")
    subprocess.run([args.yosys, "-Q", "-q", "-s", "flow.ys"], cwd=directory, check=True)
    hierarchy = json.loads((directory / "logical.json").read_text(encoding="utf-8"))["modules"]
    memory_bits = sum(int(cell["parameters"]["WIDTH"], 2) * int(cell["parameters"]["SIZE"], 2)
                      for module in hierarchy.values()
                      for cell in module["cells"].values()
                      if cell["type"] == "$mem_v2")
    return {"logical_memory_bits_before_mapping": memory_bits,
            "lut4": mapped_area(directory / "lut4.json", TOP),
            "lut6": mapped_area(directory / "lut6.json", TOP)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--bash", default="bash", help="MSYS2 Bash on Windows")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--yosys", help="optional Yosys or yowasp-yosys binary")
    parser.add_argument("--mac-lanes", type=int, nargs="+", default=[1, 4, 8], choices=(1, 2, 4, 8))
    parser.add_argument("--quick", action="store_true", help="omit the full-HD still")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if len(args.mac_lanes) != len(set(args.mac_lanes)):
        parser.error("use distinct MAC lane counts")
    versions = {"verilator": model_version(verilator_command(args, "--version")),
                "ffmpeg": model_version([args.ffmpeg, "-version"])}
    if args.yosys:
        versions["yosys"] = model_version([args.yosys, "-V"])
    variants = []
    with tempfile.TemporaryDirectory(prefix="transcodium-jpeg-") as temporary:
        directory = Path(temporary)
        for macs in args.mac_lanes:
            observed = simulate(args, directory / f"sim-{macs}", macs)
            if variants:
                baseline = variants[0]["simulation"]
                if any(row["jpeg_sha256"] != baseline[name]["jpeg_sha256"]
                       for name, row in observed.items()):
                    raise ValueError("DCT parallelism changed an encoded byte")
            result = {"mac_lanes": macs, "simulation": observed}
            if args.yosys:
                result["generic_synthesis"] = synthesize(args, directory / f"synth-{macs}", macs)
            variants.append(result)
            print(f"{macs} MAC lane(s): {len(observed)} decoded and scored cases", flush=True)
    args.output.write_text(json.dumps({
        "schema_version": 1, "profile": "baseline sequential 8-bit grayscale JPEG/MJPEG",
        "tools": versions, "clock_scenarios_mhz": CLOCK_MHZ, "variants": variants,
        "source_sha256": {name: hashlib.sha256((HERE / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                          for name in (*SOURCES, f"{TOP}_tb.cpp", "test.py")},
    }, allow_nan=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
