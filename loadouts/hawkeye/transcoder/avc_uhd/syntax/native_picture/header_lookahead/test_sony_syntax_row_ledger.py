#!/usr/bin/env python3
"""Extract original VCL4 syntax words and check a standalone row-ledger leaf."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import subprocess

from native_syntax_metadata import HERE, extract, row
from measure_overlap import QUEUE, QUEUE_SHA, SOURCE, SOURCE_SHA, budget, pinned


TOP = "avc_uhd_syntax_row_ledger"


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("vectors", "ffmpeg_oracle_source", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.output.mkdir(mode=0o700)
    words = args.output / "original-vcl4-syntax-words.txt"
    profile = extract(args.vectors, args.ffmpeg_oracle_source, words)
    helpers = run_path(str(HERE.parents[4] / "tests/hevc-native-replay/replay.py"))
    binary = helpers["resolve_tool"](args.verilator)
    environment = helpers["verilator_environment"](binary)
    bench = HERE / "sony_syntax_row_ledger_tb.cpp"
    rtl = HERE / f"{TOP}.sv"
    log_path = args.output / "build.log"
    resources = args.output / "build-resources.txt"
    with log_path.open("xb") as log:
        subprocess.run(["/usr/bin/time", "-f", "maxrss_kib=%M elapsed_seconds=%e", "-o", resources,
                        binary, "--cc", "--exe", "--build", "--Wall", "-j", "1", "--top-module", TOP,
                        "--Mdir", args.output / "obj", "-MAKEFLAGS", "OPT_FAST=-O0 OPT_SLOW=-O0 OPT_GLOBAL=-O0", rtl, bench],
                       cwd=args.output, env=environment, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=60)
    run = subprocess.check_output([args.output / f"obj/V{TOP}", words], text=True, timeout=10)
    row.require(run.startswith("SONY_SYNTAX_ROW_LEDGER_PASS macroblocks=4080 above=3840 first_row=240 wraps=16 "),
                "syntax row scoreboard did not exercise the complete original VCL4")
    result = {"schema": "hawkeye-sony-syntax-row-ledger-directed-v1", "physical": False,
              "original_slice_reconstruction_joined": False, "original_cabac_vector_trace": profile,
              "row_metadata_payload_bits": 240 * 35, "rtl_sha256": row.digest(rtl), "bench_sha256": row.digest(bench),
              "directed_log": run.strip(), "build_resources": resources.read_text().strip(),
              "fixed_residual_budget": budget(pinned(QUEUE, QUEUE_SHA), pinned(SOURCE, SOURCE_SHA))}
    (args.output / "sony-au0-vcl4-syntax-row-ledger.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(run.strip(), result["build_resources"], sep="\n")


if __name__ == "__main__":
    main()
