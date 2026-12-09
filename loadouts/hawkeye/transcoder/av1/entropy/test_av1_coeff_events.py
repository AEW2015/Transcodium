#!/usr/bin/env python3
"""Compare AV1 entropy events against the linked libaom coefficient writer."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
SCAN = HERE.parent / "scan"


def sha256(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("libaom", type=Path, help="libaom 3.8.2 source tree")
    parser.add_argument("libaom_build", type=Path, help="matching libaom build with libaom.a")
    parser.add_argument("--camera-coefficients", type=Path, help="private checked FDCT cache containing 16.i32 and 32.i32")
    parser.add_argument("--events-source", type=Path, default=HERE / "av1_coeff_events.sv",
                        help="optional staged implementation of the same AV1 coefficient events module")
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--cc", default="cc")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    rtl = (args.events_source.resolve(strict=True), SCAN / "av1_eob_symbols.sv", SCAN / "av1_coeff_context.sv")
    library = args.libaom_build / "libaom.a"
    summary = {"scope": "AV1 square DCT_DCT coefficient entropy events compared to libaom 3.8.2",
               "physical_hardware": False, "tile_cdf_and_range_coding": False,
               "libaom_archive_sha256": sha256(library),
               "libaom_coefficient_writer_sha256": sha256(args.libaom / "av1/encoder/encodetxb.c"),
               "rtl_sha256": {path.name: sha256(path) for path in rtl}, "runs": []}
    with TemporaryDirectory(prefix="hawkeye-av1-entropy-") as directory:
        work = Path(directory)
        oracle = work / "reference"
        subprocess.run([args.cc, "-std=c99", "-O2", "-I", args.libaom, "-I", args.libaom_build,
                        HERE / "av1_coeff_events_ref.c", library, "-Wl,--wrap=od_ec_encode_cdf_q15",
                        "-Wl,--wrap=od_ec_encode_bool_q15", "-lm", "-pthread", "-o", oracle], check=True)
        for size in (16, 32):
            obj = work / str(size)
            build = [args.verilator, "--cc", "--exe", "--build", "-j", "2", "-Wall", "-Wno-PINCONNECTEMPTY",
                     "--Mdir", obj, "--top-module", "av1_coeff_events", f"-GSIZE={size}", *rtl,
                     HERE / "av1_coeff_events_tb.cpp"]
            compile_log = work / f"compile-{size}.log"
            with compile_log.open("w") as output:
                result = subprocess.run(build, stdout=output, stderr=subprocess.STDOUT)
            if result.returncode:
                raise SystemExit(compile_log.read_text())
            fixture = work / f"vectors-{size}.txt"
            camera = args.camera_coefficients / f"{size}.i32" if args.camera_coefficients else None
            command = [oracle, str(size)]
            if camera:
                command.append(camera)
            with fixture.open("w") as output:
                subprocess.run(command, stdout=output, check=True)
            for stalls in (False, True):
                described = subprocess.check_output([obj / "Vav1_coeff_events", fixture, str(int(stalls))], text=True)
                result = {name: int(value) for name, value in (field.split("=") for field in described.split())}
                summary["runs"].append({"size": size, "stalls": stalls, "vectors_sha256": sha256(fixture),
                                        "camera_cache_sha256": sha256(camera) if camera else None, **result})
    serialized = json.dumps(summary, indent=2) + "\n"
    if args.receipt:
        args.receipt.write_text(serialized)
    print(serialized, end="")


if __name__ == "__main__":
    main()
