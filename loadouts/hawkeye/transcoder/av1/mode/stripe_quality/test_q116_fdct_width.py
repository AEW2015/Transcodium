#!/usr/bin/env python3
"""Stage and verify an optional 18-by-15 FDCT multiplier for the pixel-residual wrapper."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import shlex

from prove_q116_fdct_width import FORWARD_CUT, HERE, RTL, file_bytes, proof
from replay_wide_av1_transport import HAWKEYE, replace
from test_p1_q116_idct import QUALITY, simulation
from test_q116_fdct_timing import FORWARD_LINE, FORWARD_SQUARE, forward_bench


LINE = "av1_dct_line.sv"
CORE = "av1_dct_square_core.sv"
WRAPPER = "av1_fdct_square.sv"
PROOF = HERE / "p1-q116-fdct-width-proof.json"


def sources(narrow, forward):
    proven = proof(narrow, forward)
    if json.loads(json.dumps(proven)) != json.loads(PROOF.read_text()):
        raise ValueError("canonical FDCT static proof changed")
    staged = file_bytes(forward, FORWARD_CUT)
    base = (HERE / "av1_fdct_interleaved_line.sv").read_text()
    narrowed = replace(base, """module av1_fdct_interleaved_line #(
    parameter int SIZE = 32""", """module av1_fdct_interleaved_line #(
    parameter int SIZE = 32,
    parameter bit PROVEN_8BIT_RESIDUAL = 1'b0""")
    narrowed = replace(narrowed, "    localparam int ADDRESS_BITS = $clog2(SIZE);",
                       "    localparam int ADDRESS_BITS = $clog2(SIZE);\n"
                       "    localparam int PRODUCT_DATA_BITS = PROVEN_8BIT_RESIDUAL ? 18 : 20;")
    narrowed = replace(narrowed, """        assign product_a = operand_a * operand_weight_a;
        assign product_b = operand_b * operand_weight_b;""", """        // Only the pixel wrapper opts in. Preserve the 20-bit linear path
        // and the full signed input domain of generic line callers.
        logic signed [PRODUCT_DATA_BITS-1:0] product_input_a, product_input_b;
        assign product_input_a = PRODUCT_DATA_BITS'(operand_a);
        assign product_input_b = PRODUCT_DATA_BITS'(operand_b);
        assign product_a = product_input_a * operand_weight_a;
        assign product_b = product_input_b * operand_weight_b;""")
    line = replace(staged[LINE].decode(), base, narrowed)
    core = replace(staged[CORE].decode(), "    parameter bit INVERSE = 1'b0",
                   "    parameter bit INVERSE = 1'b0,\n    parameter bit PROVEN_8BIT_RESIDUAL = 1'b0")
    core = replace(core, "        av1_fdct_interleaved_line #(.SIZE(SIZE)) butterfly (",
                   "        av1_fdct_interleaved_line #(.SIZE(SIZE), .PROVEN_8BIT_RESIDUAL(PROVEN_8BIT_RESIDUAL)) butterfly (")
    wrapper = replace(staged[WRAPPER].decode(), "    av1_dct_square_core #(.SIZE(SIZE)) core (",
                      "    av1_dct_square_core #(.SIZE(SIZE), .PROVEN_8BIT_RESIDUAL(1'b1)) core (")
    return {RTL / name: text.encode() for name, text in ((LINE, line), (CORE, core), (WRAPPER, wrapper))}


def pixel_bench():
    bench = forward_bench()
    bench = replace(bench, "av1_fdct_interleaved_line #(.SIZE(SIZE)) dut",
                    "av1_fdct_interleaved_line #(.SIZE(SIZE), .PROVEN_8BIT_RESIDUAL(1'b1)) dut")
    bench = replace(bench, "    logic in_cos13;", "    logic in_cos13;\n    int input_limit;")
    bench = replace(bench, "            in_cos13 = 1'(block + slot);\n", "")
    bench = replace(bench, "                case (block % 8)",
                    "                in_cos13 = SIZE == 16 && 1'(block + slot);\n"
                    "                input_limit = (block + slot) % 2 == 0 ? (SIZE == 16 ? 3997 : 2371) : 1020;\n"
                    "                case (block % 8)")
    bench = bench.replace("20'sd524287", "value_t'(input_limit)").replace("-20'sd524288", "value_t'(-input_limit)")
    return replace(bench, "value_t'($signed(20'($urandom)))",
                   "value_t'(int'($urandom_range(2 * input_limit)) - input_limit)")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("narrow_model_project", "forward_model_project", "forward_leaf_receipt", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--libaom", type=lambda path: Path(path).resolve(strict=True), required=True)
    args = parser.parse_args()
    baseline = json.loads(args.forward_leaf_receipt.read_text())
    if baseline["libaom_sha256"] != digest(args.libaom) or baseline["candidate_sources_sha256"] != {
        str(RTL / name): FORWARD_CUT[name] for name in (LINE, CORE)
    }:
        raise ValueError("expected leaf receipt and libaom for the sealed forward cut")
    candidate = sources(args.narrow_model_project, args.forward_model_project)
    args.output.mkdir(mode=0o700)
    stage = args.output / "candidate"
    stage.mkdir()
    for name, data in candidate.items():
        (stage / name.name).write_bytes(data)
    benches = {}
    for label, text in (("generic", forward_bench()), ("pixel-residual", pixel_bench())):
        path = args.output / label / f"{FORWARD_LINE}.sv"
        path.parent.mkdir()
        path.write_text(text)
        benches[label] = path
    lint = args.output / "inverse_width.vlt"
    lint.write_text('`verilator_config\n'
                    'lint_off -rule UNUSEDSIGNAL -file "*/av1_dct_line.sv" -match "*operand_weight_a*"\n'
                    'lint_off -rule UNUSEDSIGNAL -file "*/av1_dct_line.sv" -match "*operand_weight_b*"\n')
    helper = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](args.verilator)
    environment = helper["verilator_environment"](tool)
    linker = f"{shlex.quote(str(args.libaom))} -lm -lpthread"
    results = {}
    for size, stages in ((16, 7), (32, 9)):
        lines = {}
        for label, bench in benches.items():
            line = simulation(tool, environment, args.output / f"{label}-line-{size}", FORWARD_LINE, size,
                              (lint, stage / LINE, bench), ("--binary", "--timing", "-Wno-BLKSEQ"))
            if (line["compared_stages"] != 160 * 4 * stages or line["compared_lanes"] != 160 * 4 * stages * size
                    or not line["stalled_outputs"]):
                raise ValueError("incomplete exact forward stage or output stall coverage")
            lines[label] = line
        square_options = ("--cc", "--exe", "--build", "-CFLAGS", f"-DFDCT_SIZE={size}", "-LDFLAGS", linker)
        square = simulation(tool, environment, args.output / f"pixel-square-{size}", FORWARD_SQUARE, size,
                            (lint, stage / LINE, stage / CORE, stage / WRAPPER, QUALITY / f"{FORWARD_SQUARE}_tb.cpp"), square_options)
        reference = baseline["results"][str(size)]["libaom_forward_square"]["candidate"]
        if square != reference or square["coefficients"] != 260 * size * size:
            raise ValueError("the optional width changed exact coefficients or forward-square timing")
        results[size] = {"exact_tagged_line": lines, "pixel_square_libaom": square}
    result = {"scope": "q116 optional narrow forward multiplier data for the 8-bit pixel residual wrapper",
              "physical_hardware": False, "routed_timing": False, "width_proof_sha256": digest(PROOF),
              "forward_leaf_sha256": digest(args.forward_leaf_receipt), "libaom_sha256": digest(args.libaom),
              "candidate_sources_sha256": {str(name): sha256(data).hexdigest() for name, data in candidate.items()},
              "line_testbench_sha256": {label: digest(path) for label, path in benches.items()}, "results": results}
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
