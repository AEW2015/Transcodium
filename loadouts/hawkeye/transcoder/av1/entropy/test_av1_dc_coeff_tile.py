#!/usr/bin/env python3
"""Check transform-to-range bytes on Blackmagic blocks with a libaom C oracle."""

import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
QUALITY = HERE.parent / "quality"
SCAN = HERE.parent / "scan"
WRITER = HERE.parents[2] / "quartus/prores-hevc-1080p/pcm-rtl/av1_tile_range_writer.sv"
TOP = "av1_dc_coeff_tile"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="verified 1920×1080 P1 FPGA scaler NV12 capture")
    parser.add_argument("output", type=Path, help="new private scratch directory")
    parser.add_argument("--libaom-source", type=Path, required=True)
    parser.add_argument("--libaom", type=Path, required=True)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--cc", default="cc")
    parser.add_argument("--frames", type=int, default=6)
    parser.add_argument("--live-context", action="store_true", help="run a causal 2×2 tile using live neighbor contexts")
    args = parser.parse_args()
    if args.frames < 1:
        parser.error("at least one picture is required")
    work = args.output.resolve()
    work.mkdir(mode=0o700)
    libaom = args.libaom.resolve(strict=True)
    c_compiler = [args.cc, "-std=c99", "-O2", "-I", args.libaom_source, "-I", libaom.parent]
    coefficients, range_oracle = work / "coefficients.o", work / "libaom-range"
    subprocess.run([*c_compiler, "-DAV1_REFERENCE_COEFF_EVENTS_NO_MAIN", "-c", HERE / "av1_coeff_events_ref.c",
                    "-o", coefficients], check=True)
    subprocess.run([*c_compiler, HERE / "av1_coeff_cdf_ref.c", libaom, "-lm", "-pthread", "-o", range_oracle], check=True)
    options = f"{shlex.quote(str(coefficients))} {shlex.quote(str(libaom))} -lm -pthread " + (
        "-Wl,--wrap=od_ec_encode_cdf_q15 -Wl,--wrap=od_ec_encode_bool_q15"
    )
    sources = [*sorted(QUALITY.glob("*.sv")), HERE.parent / "intra/av1_dc_predict_square.sv", WRITER]
    sources.extend(SCAN / f"{name}.sv" for name in ("av1_coeff_scan", "av1_coeff_context", "av1_eob_symbols",
                                                    "av1_dc_scanned_block"))
    sources.extend(HERE / f"{name}.sv" for name in ("av1_coeff_events", "av1_dc_entropy_block", "av1_coeff_cdf",
                                                    "av1_coeff_tile_writer", TOP))
    top = TOP
    extra = []
    if args.live_context:
        top = "av1_dc_live_coeff_tile"
        sources.extend(HERE / "neighbors" / f"{name}.sv" for name in ("av1_coeff_neighbors", top))
        extra = ["-GBLOCK_COLUMNS=2", "-GBLOCK_ROWS=2", "-CFLAGS", "-DAV1_LIVE_NEIGHBORS"]
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    environment = runpy.run_path(str(HERE.parents[2] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    lint = work / "writer-lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule UNUSEDSIGNAL -file "*/av1_tile_range_writer.sv"\n')
    with (work / "build.log").open("w") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "-Wall", "-Wno-PINCONNECTEMPTY", "-j", "2",
                        "--top-module", top, "--Mdir", work / "obj", f"-I{QUALITY}", f"-I{HERE}", *extra,
                        "-LDFLAGS", options, lint, *sources, HERE / f"{TOP}_tb.cpp"], env=environment(verilator),
                       stdout=log, stderr=log, check=True)
    transcript = subprocess.check_output([work / "obj" / f"V{top}", args.capture.resolve(), work / "tile-",
                                          str(args.frames)], text=True)
    runs = []
    for line in transcript.splitlines():
        picture, events, pixels, cycles = map(int, line.split())
        if picture != len(runs):
            raise ValueError("unexpected original picture order")
        arguments = [range_oracle, "events", "100", "1", work / f"tile-{picture}.events"]
        terminal = subprocess.check_output(arguments, text=True).splitlines()[-1]
        label, size, encoded = terminal.split()
        observed = (work / f"tile-{picture}.bin").read_bytes()
        if label != "D" or int(size) != len(observed) or bytes.fromhex(encoded) != observed:
            raise ValueError(f"picture {picture} coefficient bytes differ from libaom")
        runs.append({"picture": picture, "coefficient_events": events, "matched_reconstructed_pixels": pixels,
                     "cycles": cycles,
                     "range_bytes": len(observed), "range_sha256": sha256(observed).hexdigest()})
    if len(runs) != args.frames:
        raise ValueError("missing original picture results")
    receipt = {"scope": "Four selected luma and chroma block groups per original Blackmagic scaler picture",
               "full_av1_bitstream": False, "physical_hardware": False,
               "matched_reconstructed_pixels": sum(run["matched_reconstructed_pixels"] for run in runs),
               "tiles": runs}
    if args.live_context:
        receipt["scope"] = "Causal 2×2 luma/Cb/Cr transform-block crop of original Blackmagic P1 scaler output"
        receipt["matched_block_summaries"] = len(runs) * 12
        receipt["matched_coefficient_events"] = sum(run["coefficient_events"] for run in runs)
        receipt["matched_range_bytes"] = sum(run["range_bytes"] for run in runs)
        receipt["summary_and_pixels_retired_in_both_orders"] = True
        with args.capture.open("rb") as capture:
            receipt["source_nv12_sha256"] = file_digest(capture, "sha256").hexdigest()
        receipt["compiled_sources_sha256"] = {source.name: sha256(source.read_bytes()).hexdigest()
                                              for source in (*sources, HERE / f"{TOP}_tb.cpp")}
    serialized = json.dumps(receipt, indent=2) + "\n"
    (work / "result.json").write_text(serialized)
    print(serialized, end="")


if __name__ == "__main__":
    main()
