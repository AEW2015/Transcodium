"""Build and run technology-agnostic Verilator stream regressions."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent


def build_model(args, top, sources, directory):
    build = directory / top
    command = [args.verilator, "--cc", "--exe", "--build", "--assert", "-Wall",
               "--top-module", top, "--Mdir", build.as_posix(), "-CFLAGS", "-std=c++17",
               *(source.as_posix() for source in sources)]
    if os.name == "nt":
        command = [args.bash, "-c", 'exec "$@"', "verilator", *command]
    subprocess.run(command, check=True, stdout=sys.stderr)
    executable = build / f"V{top}"
    return executable.with_suffix(".exe") if os.name == "nt" else executable


def verify_qoi(args, directory):
    top = "qoi_encoder"
    executable = build_model(args, top, [HERE / f"{top}.sv", HERE / f"{top}_tb.cpp"], directory)
    report = subprocess.check_output([str(executable), str(directory)], text=True)
    for encoded in sorted(directory.glob("*.qoi")):
        decoded = subprocess.check_output(
            [args.ffmpeg, "-nostdin", "-v", "error", "-i", str(encoded),
             "-frames:v", "1", "-c:v", "rawvideo", "-threads", "1", "-pix_fmt", "rgba",
             "-f", "rawvideo", "-"])
        if decoded != encoded.with_suffix(".rgba").read_bytes():
            raise ValueError(f"{encoded.name}: independent FFmpeg decode differs from input")
    if len(list(directory.glob("*.qoi"))) != 4:
        raise ValueError("expected four QOI outputs")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--bash", default="bash", help="MSYS2 Bash on Windows")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="independent QOI decoder")
    parser.add_argument("--report", type=Path, help="write transport cycle measurements as CSV")
    parser.add_argument("--qoi-report", type=Path, help="write QOI cycle measurements as CSV")
    parser.add_argument("--cadence-report", type=Path, help="write paced raw-video measurements as CSV")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="transcodium-verilator-") as build:
        directory = Path(build)
        top = "stream_bank"
        executable = build_model(args, top,
                                 [HERE / "stream_framer.sv", HERE / f"{top}.sv",
                                  HERE / f"{top}_tb.cpp"], directory)
        report = subprocess.check_output([str(executable)], text=True)
        cadence = subprocess.check_output([str(executable), "cadence"], text=True)
        qoi_report = verify_qoi(args, directory)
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


if __name__ == "__main__":
    main()
