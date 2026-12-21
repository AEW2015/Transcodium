#!/usr/bin/env python3
"""Check the q116 interleaved inverse DCT at each butterfly and reconstructed pixel."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import shlex
import subprocess

from replay_wide_av1_transport import HAWKEYE
import stage_p1_q116_idct as idct
from stage_p1_wide_av1 import sha
import stage_q116_idct_four_register as four_register


HERE = Path(__file__).resolve().parent
QUALITY = HERE.parents[1] / "quality"
SQUARE_SYMBOL = "av1_idct_square"
LINE_SYMBOL = "av1_idct_interleaved_line_tb"


def simulation(tool, environment, work, top, size, sources, options):
    commands = [tool, "-Wall", "-j", "1", "--top-module", top, "--Mdir", work,
                f"-I{QUALITY}", f"-GSIZE={size}", *options, *sources]
    with work.with_suffix(".build.log").open("xb") as log:
        subprocess.run(commands, env=environment, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=300)
    result = subprocess.run([work / f"V{top}"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, check=True, timeout=120).stdout
    print(result.splitlines()[0], flush=True)
    return {key: int(value) for key, value in re.findall(r"(\w+)\s*=\s*(\d+)", result.splitlines()[0])}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control_project", type=lambda path: Path(path).resolve())
    parser.add_argument("output", type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--libaom", required=True, type=lambda path: Path(path).resolve(strict=True))
    parser.add_argument("--four-register", action="store_true",
                        help="compare the whole-vector register with the exact 17×14 q116 control")
    args = parser.parse_args()
    recipe = four_register if args.four_register else idct
    candidate = recipe.sources(args.control_project)
    args.output.mkdir(mode=0o700)
    inputs = args.output / "candidate"
    inputs.mkdir()
    for name, data in candidate.items():
        (inputs / Path(name).name).write_bytes(data)
    tools = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))
    tool = tools["resolve_tool"](args.verilator)
    environment = tools["verilator_environment"](tool)
    linker_flags = f"{shlex.quote(str(args.libaom))} -lm -lpthread"
    bench = HERE / f"{LINE_SYMBOL}.sv"
    lint_args = ()
    if args.four_register:
        bench = args.output / bench.name
        bench.write_text(four_register.line_testbench((HERE / bench.name).read_text()))
        lint = args.output / "prove_narrow_sign_extension.vlt"
        lint.write_text('`verilator_config\n'
                        'lint_off -rule UNUSEDSIGNAL -file "*/av1_dct_line.sv" -match "*operand_weight_a*"\n'
                        'lint_off -rule UNUSEDSIGNAL -file "*/av1_dct_line.sv" -match "*operand_weight_b*"\n')
        lint_args = (lint,)

    rows = {}
    for size in (16, 32):
        staged = tuple(inputs / Path(name).name for name in (idct.LINE, idct.SQUARE))
        baseline = tuple(args.control_project / name for name in (idct.LINE, idct.SQUARE))
        line = simulation(tool, environment, args.output / f"line-{size}", LINE_SYMBOL, size,
                          (*lint_args, staged[0], bench),
                          ("--binary", "--timing", "-Wno-BLKSEQ"))
        if (line["compared_stages"] != 160 * 4 * (9 if size == 32 else 7)
                or line["compared_lanes"] != size * line["compared_stages"]
                or line["stalled_outputs"] == 0):
            raise ValueError("incomplete IDCT tagged stage comparison")
        results = {}
        for label, sources in (("control", baseline), ("candidate", staged)):
            square = simulation(tool, environment, args.output / f"{label}-{size}", SQUARE_SYMBOL, size,
                                (*lint_args, *sources, QUALITY / f"{SQUARE_SYMBOL}.sv", QUALITY / f"{SQUARE_SYMBOL}_tb.cpp"),
                                ("--cc", "--exe", "--build", "-CFLAGS", f"-DFDCT_SIZE={size}",
                                 "-LDFLAGS", linker_flags))
            if (square["checked_pixels"] != 256 * size * size or square["output_stalls"] == 0):
                raise ValueError("incomplete libaom reconstructed pixel comparison")
            results[label] = square
        expected_delta = size // 2 if args.four_register else -(size // 2)
        if results["candidate"]["peak_no_stall_cycles"] - results["control"]["peak_no_stall_cycles"] != expected_delta:
            raise ValueError("the interleaved IDCT did not preserve the modeled line issue rate")
        rows[size] = {"tagged_stages": line, "stock_libaom_pixel_check": results}
    result = {"scope": "q116 directed inverse DCT RTL comparison",
              "physical_hardware": False, "routed_timing": False,
              "control_sources_sha256": recipe.CONTROL_SHA,
              "candidate_sources_sha256": {name: sha(data) for name, data in candidate.items()},
              "results": rows}
    if args.four_register:
        result["testbench_sha256"] = sha(bench.read_bytes())
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
