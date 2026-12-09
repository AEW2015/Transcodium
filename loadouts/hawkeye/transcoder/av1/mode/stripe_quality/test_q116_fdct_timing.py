#!/usr/bin/env python3
"""Verify exact forward stages, complete libaom transforms and inverse timing."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shlex

from replay_wide_av1_transport import HAWKEYE, replace
from stage_p1_q116_idct import LINE, SQUARE
from stage_p1_wide_av1 import sha
from stage_q116_fdct_timing import sources
from stage_q116_idct_four_register import CONTROL_SHA, line_testbench
from test_p1_q116_idct import HERE, LINE_SYMBOL, QUALITY, simulation


FORWARD_LINE = "av1_fdct_interleaved_line_tb"
FORWARD_SQUARE = "av1_fdct_square"
INVERSE_SQUARE = "av1_idct_square"


def forward_bench():
    test = line_testbench((HERE / f"{LINE_SYMBOL}.sv").read_text())
    test = test.replace("av1_idct_interleaved_line", "av1_fdct_interleaved_line")
    test = test.replace("inverse", "forward").replace("IDCT_STAGES_EXACT", "FDCT_STAGES_EXACT")
    test = replace(test, "    logic [1:0] input_slot;", "    logic [1:0] input_slot;\n    logic in_cos13;")
    test = replace(test, "av1_dct_line #(.SIZE(SIZE), .INVERSE(1'b1)) model (", "av1_dct_line #(.SIZE(SIZE)) model (")
    test = replace(test, ".in_ready(ready), .in_cos13(1'b0),", ".in_ready(ready), .in_cos13,")
    test = replace(test, "            input_slot = 2'(slot);",
                   "            input_slot = 2'(slot);\n            in_cos13 = 1'(block + slot);")
    test = test.replace("20'sd32767", "20'sd524287").replace("-20'sd32768", "-20'sd524288")
    return replace(test, "default: sample_bits[lane] = value_t'($signed(16'($urandom)));",
                   "default: sample_bits[lane] = value_t'($signed(20'($urandom)));")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("narrow_project", type=lambda path: Path(path).resolve(strict=True))
    parser.add_argument("output", type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--libaom", required=True, type=lambda path: Path(path).resolve(strict=True))
    args = parser.parse_args()
    candidate = sources(args.narrow_project)
    args.output.mkdir(mode=0o700)
    stage = args.output / "candidate"
    stage.mkdir()
    for name, data in candidate.items():
        (stage / Path(name).name).write_bytes(data)
    bench = args.output / f"{FORWARD_LINE}.sv"
    bench.write_text(forward_bench())
    lint = args.output / "inverse_width.vlt"
    # The proved narrow inverse ports discard a redundant sign bit.
    lint.write_text('`verilator_config\n'
                    'lint_off -rule UNUSEDSIGNAL -file "*/av1_dct_line.sv" -match "*operand_weight_a*"\n'
                    'lint_off -rule UNUSEDSIGNAL -file "*/av1_dct_line.sv" -match "*operand_weight_b*"\n')

    helper = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](args.verilator)
    environment = helper["verilator_environment"](tool)
    linker = f"{shlex.quote(str(args.libaom))} -lm -lpthread"
    baseline = tuple(args.narrow_project / name for name in (LINE, SQUARE))
    staged = tuple(stage / Path(name).name for name in (LINE, SQUARE))
    result = {}
    for size, stages, inverse_cycles in ((16, 7, 456), (32, 9, 1296)):
        line = simulation(tool, environment, args.output / f"line-{size}", FORWARD_LINE, size,
                          (lint, staged[0], bench), ("--binary", "--timing", "-Wno-BLKSEQ"))
        if (line["compared_stages"] != 160 * 4 * stages or line["compared_lanes"] != size * line["compared_stages"]
                or line["stalled_outputs"] == 0):
            raise ValueError("incomplete signed forward stage or stall coverage")
        square_options = ("--cc", "--exe", "--build", "-CFLAGS", f"-DFDCT_SIZE={size}", "-LDFLAGS", linker)
        forward = {}
        for label, files in (("control", baseline), ("candidate", staged)):
            forward[label] = simulation(tool, environment, args.output / f"forward-{label}-{size}", FORWARD_SQUARE, size,
                                        (lint, *files, QUALITY / f"{FORWARD_SQUARE}.sv", QUALITY / f"{FORWARD_SQUARE}_tb.cpp"),
                                        square_options)
        if (forward["control"] != forward["candidate"] or forward["candidate"]["coefficients"] != 260 * size * size
                or not forward["candidate"]["output_stalls"]):
            raise ValueError("the forward square transform changed its exact coefficients or issue schedule")
        inverse = simulation(tool, environment, args.output / f"inverse-candidate-{size}", INVERSE_SQUARE, size,
                             (lint, *staged, QUALITY / f"{INVERSE_SQUARE}.sv", QUALITY / f"{INVERSE_SQUARE}_tb.cpp"),
                             square_options)
        if (inverse["checked_pixels"] != 256 * size * size or inverse["peak_no_stall_cycles"] != inverse_cycles
                or not inverse["output_stalls"]):
            raise ValueError("the forward timing stage changed inverse block latency or pixel coverage")
        result[size] = {"tagged_forward_stages": line, "libaom_forward_square": forward, "libaom_unchanged_inverse_square": inverse}

    receipt = {"scope": "Four-register forward DCT timing cut on the exact narrow q116 sources",
               "physical_hardware": False, "routed_timing": False, "control_sources_sha256": CONTROL_SHA,
               "candidate_sources_sha256": {name: sha(data) for name, data in candidate.items()},
               "line_testbench_sha256": sha(bench.read_bytes()), "libaom_sha256": sha(args.libaom.read_bytes()),
               "results": result}
    (args.output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
