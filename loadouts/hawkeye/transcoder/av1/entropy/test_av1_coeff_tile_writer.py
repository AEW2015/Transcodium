#!/usr/bin/env python3
"""Verify adaptive AV1 coefficient CDF endpoints and P1 range-coded tile bytes."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from stage_av1_coeff_cdf_rom import stage as stage_seed_rom, stage_comparison


HERE = Path(__file__).resolve().parent
WRITER = HERE.parents[2] / "quartus/prores-hevc-1080p/pcm-rtl/av1_tile_range_writer.sv"
DEFAULTS = HERE / "av1_coeff_cdf_defaults.svh"
CDF = HERE / "av1_coeff_cdf.sv"
TILE = HERE / "av1_coeff_tile_writer.sv"


def sha256(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("libaom", type=Path, help="libaom 3.8.2 source tree")
    parser.add_argument("libaom_build", type=Path, help="matching libaom build with libaom.a")
    parser.add_argument("--camera-coefficients", type=Path, help="private checked camera FDCT cache")
    parser.add_argument("--regenerate-defaults", action="store_true", help="rewrite the checked coefficient CDF ROM")
    parser.add_argument("--compare-small-seed-rom", action="store_true", help="compare the CDF seed ROM every cycle")
    parser.add_argument("--range-writer", type=lambda value: Path(value).resolve(), default=WRITER)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--cc", default="cc")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("at least one compiler worker is required")
    library = args.libaom_build / "libaom.a"
    c_flags = [args.cc, "-std=c99", "-Wall", "-Werror", "-O2", "-I", args.libaom, "-I", args.libaom_build]
    with TemporaryDirectory(prefix="hawkeye-av1-cdf-") as directory:
        work = Path(directory)
        reference = work / "reference"
        subprocess.run([*c_flags, HERE / "av1_coeff_cdf_ref.c", library, "-lm", "-pthread", "-o", reference], check=True)
        defaults = subprocess.check_output([reference, "rom"])
        if args.regenerate_defaults:
            DEFAULTS.write_bytes(defaults)
        elif defaults != DEFAULTS.read_bytes():
            raise SystemExit("Checked coefficient CDF ROM differs from libaom")

        camera_files = []
        if args.camera_coefficients:
            coeff_oracle = work / "coeff_reference"
            subprocess.run([*c_flags, HERE / "av1_coeff_events_ref.c", library, "-Wl,--wrap=od_ec_encode_cdf_q15",
                            "-Wl,--wrap=od_ec_encode_bool_q15", "-lm", "-pthread", "-o", coeff_oracle], check=True)
            for size in (16, 32):
                path = work / f"events-{size}.txt"
                with path.open("w") as output:
                    subprocess.run([coeff_oracle, str(size), args.camera_coefficients / f"{size}.i32"],
                                   stdout=output, check=True)
                camera_files.append(path)
        vectors = work / "tiles.txt"
        with vectors.open("w") as output:
            subprocess.run([reference, *camera_files], stdout=output, check=True)

        rtl = (CDF, TILE, args.range_writer)
        receipt_inputs = (*rtl, DEFAULTS)
        model_cwd = None
        if args.compare_small_seed_rom:
            candidate, seeds = stage_seed_rom(CDF, DEFAULTS, work / "seed-rom")
            models = stage_comparison(CDF, candidate, work / "cdf-comparison")
            rtl = (*models, TILE, args.range_writer)
            receipt_inputs = (*rtl, DEFAULTS, seeds)
            model_cwd = seeds.parent

        obj = work / "obj"
        build = [args.verilator, "--cc", "--exe", "--build", "-j", str(args.jobs), "--public-flat-rw", "--Mdir", obj,
                 "-Wall", "-Wno-UNUSEDSIGNAL", "--top-module", "av1_coeff_tile_writer", f"-I{HERE}", *rtl,
                 HERE / "av1_coeff_tile_writer_tb.cpp"]
        compile_log = work / "compile.log"
        with compile_log.open("w") as output:
            result = subprocess.run(build, stdout=output, stderr=subprocess.STDOUT)
        if result.returncode:
            raise SystemExit(compile_log.read_text())

        report = {"scope": "Coefficient-only tile CDF endpoints and range bytes compared against stock libaom",
                  "physical_hardware": False, "frame_headers": False, "has_camera_coefficients": bool(camera_files),
                  "libaom_archive_sha256": sha256(library), "vectors_sha256": sha256(vectors),
                  "rtl_sha256": {path.name: sha256(path) for path in receipt_inputs}, "runs": []}
        if args.compare_small_seed_rom:
            report["small_seed_rom"] = {"cycle_equivalent": True, "rows": 1088, "word_bits": 48,
                                        "control_sha256": sha256(CDF), "candidate_sha256": sha256(candidate)}
        for stalls in (False, True):
            described = subprocess.check_output([obj / "Vav1_coeff_tile_writer", vectors, str(int(stalls))],
                                                cwd=model_cwd, text=True)
            numbers = {key: int(number) for key, number in (field.split("=") for field in described.split())}
            report["runs"].append({"stalls": stalls, **numbers})
    serialized = json.dumps(report, indent=2) + "\n"
    if args.receipt:
        args.receipt.write_text(serialized)
    print(serialized, end="")


if __name__ == "__main__":
    main()
