"""Build and run technology-agnostic Verilator stream regressions."""

import argparse
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent


def verilator_command(args, *options):
    command = [args.verilator, *options]
    if os.name == "nt":
        command = [args.bash, "-c", 'exec "$@"', "verilator", *command]
    return command


def build_model(args, top, sources, directory, parameters=()):
    build = directory / top
    command = verilator_command(
        args, "--cc", "--exe", "--build", "--assert", "-Wall",
        "--top-module", top, "--Mdir", build.as_posix(), "-CFLAGS", "-std=c++17", *parameters,
        *(source.as_posix() for source in sources))
    subprocess.run(command, check=True, stdout=sys.stderr)
    executable = build / f"V{top}"
    return executable.with_suffix(".exe") if os.name == "nt" else executable


def score(count, errors, squared_error, max_error, depth):
    if count <= 0:
        raise ValueError("quality score requires at least one compared sample")
    mse = squared_error / count
    return {"samples": count, "mismatches": errors, "max_absolute_error": max_error,
            "mse": mse, "psnr_db": round(10 * math.log10(((1 << depth) - 1) ** 2 / mse), 6)
            if mse else "+inf"}


def verify_qoi(args, directory, raster=False, overlap=False):
    top = "qoi_encoder"
    parameters = ("-GOVERLAP_DRAIN=1",) if overlap else ()
    executable = build_model(args, top, [HERE / f"{top}.sv", HERE / f"{top}_tb.cpp"], directory,
                             parameters)
    command = [str(executable), str(directory)]
    if raster:
        command.append("raster")
    report = subprocess.check_output(command, text=True)
    cases = []
    for fixture in csv.DictReader(io.StringIO(report)):
        name = fixture["fixture"]
        encoded = directory / f"{name}.qoi"
        decoded = subprocess.check_output(
            [args.ffmpeg, "-nostdin", "-v", "error", "-i", str(encoded),
             "-frames:v", "1", "-c:v", "rawvideo", "-threads", "1", "-pix_fmt", "rgba",
             "-f", "rawvideo", "-"])
        reference = encoded.with_suffix(".rgba").read_bytes()
        width, height = int(fixture["width"]), int(fixture["height"])
        if len(reference) != width * height * 4 or len(decoded) != len(reference):
            raise ValueError(f"{encoded.name}: unexpected decoded or reference frame size")
        exact = decoded == reference
        channels = {}
        for index, channel in enumerate(("r", "g", "b", "a")):
            if exact:
                channels[channel] = score(width * height, 0, 0, 0, 8)
            else:
                differences = [abs(a - b) for a, b in zip(decoded[index::4], reference[index::4])]
                channels[channel] = score(len(differences), sum(value != 0 for value in differences),
                                          sum(value * value for value in differences), max(differences), 8)
        cases.append({
            "fixture": name, "width": width, "height": height,
            "encoded_channels": 4 if int(fixture["rgba"]) else 3,
            "stalls": bool(int(fixture["stalls"])), "cycles": int(fixture["cycles"]),
            "encoded_bytes": int(fixture["encoded_bytes"]),
            "encoded_sha256": hashlib.sha256(encoded.read_bytes()).hexdigest(),
            "reference_rgba_sha256": hashlib.sha256(reference).hexdigest(),
            "decoded_rgba_sha256": hashlib.sha256(decoded).hexdigest(),
            "exact": exact, "channels": channels,
        })
    expected = ({"hd_flat", "hd_gradient", "hd_noise", "hd_noise_stalled"} if raster else
                {"single", "rgb", "rgba", "rgba_unstalled"})
    if len(cases) != len(expected) or {case["fixture"] for case in cases} != expected:
        raise ValueError("expected four QOI outputs")
    return report, cases


def raw_quality(cadence):
    cases = []
    for row in csv.DictReader(io.StringIO(cadence)):
        planes = {}
        frames = int(row["decoded_frames"])
        for plane, samples_per_row in (("y", 32), ("cb", 16), ("cr", 16)):
            planes[plane] = score(int(row[f"{plane}_samples"]), int(row[f"{plane}_errors"]),
                                  int(row[f"{plane}_squared_error"]), int(row[f"{plane}_max_error"]), 10)
            if planes[plane]["samples"] != frames * 12 * samples_per_row or frames != 16:
                raise ValueError(f"Unexpected raw-video sample count for {plane}")
        cases.append({
            "offered_fps": int(row["offered_fps"]), "lanes": int(row["lanes"]),
            "shared_sink": bool(int(row["shared_sink"])), "lane": int(row["lane"]),
            "frames": frames, "delivered_fps": float(row["delivered_fps"]),
            "deadline_misses": int(row["deadline_misses"]),
            "max_frame_latency_cycles": int(row["max_frame_latency_cycles"]),
            "planes": planes,
        })
    if len(cases) != 42:
        raise ValueError(f"Expected 42 raw-video lane results, got {len(cases)}")
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--bash", default="bash", help="MSYS2 Bash on Windows")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="independent QOI decoder")
    parser.add_argument("--report", type=Path, help="write transport cycle measurements as CSV")
    parser.add_argument("--qoi-report", type=Path, help="write QOI cycle measurements as CSV")
    parser.add_argument("--cadence-report", type=Path, help="write paced raw-video measurements as CSV")
    parser.add_argument("--quality-report", type=Path, help="write reconstruction measurements as JSON")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="transcodium-verilator-") as build:
        directory = Path(build)
        top = "stream_bank"
        executable = build_model(args, top,
                                 [HERE / "stream_framer.sv", HERE / f"{top}.sv",
                                  HERE / f"{top}_tb.cpp"], directory)
        report = subprocess.check_output([str(executable)], text=True)
        paced = subprocess.run([str(executable), "cadence"], capture_output=True, text=True)
        if paced.stderr:
            print(paced.stderr, end="", file=sys.stderr)
        cadence = paced.stdout
        raw = raw_quality(cadence)
        qoi_report, qoi = verify_qoi(args, directory)
    if args.report:
        args.report.write_text(report, encoding="utf-8")
    else:
        print(report, end="")
    if args.qoi_report:
        args.qoi_report.write_text(qoi_report, encoding="utf-8")
    else:
        print(qoi_report, end="", file=sys.stderr)
    if args.cadence_report:
        args.cadence_report.write_text(cadence, encoding="utf-8")
    else:
        print(cadence, end="", file=sys.stderr)
    if args.quality_report:
        versions = {
            "verilator": subprocess.check_output(verilator_command(args, "--version"), text=True).strip(),
            "ffmpeg": subprocess.check_output([args.ffmpeg, "-version"], text=True).splitlines()[0],
        }
        quality = {
            "schema_version": 1, "tools": versions,
            "raw_video": {"method": "ST 2110-20 RFC 4175 sample comparison",
                          "width": 32, "height": 12, "bit_depth": 10,
                          "sampling": "YCbCr 4:2:2", "assumed_clock_hz": 180000,
                          "lane_results": raw},
            "qoi": {"method": "independent FFmpeg decode compared in RGBA",
                    "bit_depth": 8, "fixtures": qoi},
        }
        args.quality_report.write_text(json.dumps(quality, indent=2, allow_nan=False) + "\n",
                                       encoding="utf-8")
    paced.check_returncode()
    if not all(case["exact"] for case in qoi):
        parser.exit(1, "At least one QOI fixture differs from its source pixels.\n")


if __name__ == "__main__":
    main()
