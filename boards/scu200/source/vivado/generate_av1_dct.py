#!/usr/bin/env python3
"""Translate the pinned libaom DCT butterflies into registered RTL stages.

The input source and output algorithm derive from libaom, BSD-2-Clause and
Alliance for Open Media Patent License 1.0. See the upstream LICENSE/PATENTS.
"""
import argparse
from pathlib import Path
import re


def butterfly_stages(source, kind, width):
    body = source.split(f"void av1_{kind}dct{width}(", 1)[1].split("\nvoid ", 1)[0]
    stages = []
    for stage in re.split(r"// stage \d+[^\n]*", body)[1:]:
        assignments = re.findall(r"bf1\[(\d+)\] = ([^;]+);", stage)
        if assignments:
            assert [int(index) for index, _ in assignments] == list(range(width))
            stages.append([expr.replace("\n", " ").strip() for _, expr in assignments])
    assert len(stages) == {8: 5, 16: 7}[width]
    return stages


def coefficient_table(source):
    data = source.split("av1_cospi_arr_data[4][64] = {", 1)[1].split("};", 1)[0]
    by_bit = {10 + i: list(map(int, re.findall(r"-?\d+", row)))
              for i, row in enumerate(re.findall(r"{([^{}]+)}", data))}
    assert all(len(row) == 64 for row in by_bit.values())
    return by_bit


def emit_module(kind, width, stages, table):
    inverse = kind == "i"
    name = f"av1_{kind}dct{width}_pipe"
    last = len(stages)
    lines = [f"""module {name}(
    input logic clk, reset, in_valid,
    input logic cos12,
    input logic signed [17:0] samples [0:{width-1}],
    output logic out_valid,
    output logic signed [17:0] result [0:{width-1}]
);
    function automatic logic signed [17:0] clamp16(input logic signed [18:0] x);
        if (x > 32767) return 18'sd32767;
        if (x < -32768) return -18'sd32768;
        return 18'(x);
    endfunction"""]
    latency = 0
    for i, stage in enumerate(stages, 1):
        lines.append(f"    logic signed [17:0] s{i} [0:{width-1}];")
        rotations = any(expr.startswith("half_btf") for expr in stage)
        latency += 2 if rotations else 1
        for lane, expr in enumerate(stage):
            prev = "samples" if i == 1 else f"s{i-1}"
            dest = f"s{i}[{lane}]"
            expr = re.sub(r"\b(?:input|bf0)\[", prev + "[", expr)
            if expr.startswith("half_btf"):
                a, x, b, y, bit = expr[9:-1].split(", ")
                assert bit == "cos_bit"
                tag = f"m{i}_{lane}"
                lines.append(f"    (* use_dsp = \"yes\" *) logic signed [32:0] {tag}a, {tag}b;")
                coeffs = []
                for coeff in (a, b):
                    row = int(re.search(r"\[(\d+)\]", coeff)[1])
                    sign = "-" if coeff.startswith("-") else ""
                    if inverse or width == 8:
                        bit = 12 if inverse else 13
                        coeffs.append(f"{sign}15'sd{table[bit][row]}")
                    else:
                        coeffs.append(f"(cos12 ? {sign}15'sd{table[12][row]} : {sign}15'sd{table[13][row]})")
                lines.append(f"    always_ff @(posedge clk) begin {tag}a <= {x} * {coeffs[0]}; {tag}b <= {y} * {coeffs[1]}; end")
                def rnd(bit):
                    return f"18'(({tag}a + {tag}b + 33'sd{1 << (bit-1)}) >>> {bit})"
                rhs = rnd(12) if inverse else rnd(13) if width == 8 else f"cos12 ? {rnd(12)} : {rnd(13)}"
                lines.append(f"    always_ff @(posedge clk) {dest} <= {rhs};")
            else:
                expr = expr.replace("clamp_value(", "clamp16(").replace(", stage_range[stage]", "")
                if rotations:
                    lines.append(f"    logic signed [17:0] hold{i}_{lane};")
                    lines.append(f"    always_ff @(posedge clk) begin hold{i}_{lane} <= {expr}; {dest} <= hold{i}_{lane}; end")
                else:
                    lines.append(f"    always_ff @(posedge clk) {dest} <= {expr};")
    lines += [
        f"    logic [{latency-1}:0] valid_pipe;",
        "    always_ff @(posedge clk) begin",
        "        if (reset) valid_pipe <= 0;",
        f"        else valid_pipe <= {{valid_pipe[{latency-2}:0], in_valid}};",
        "    end",
        f"    assign out_valid = valid_pipe[{latency-1}];",
        f"    assign result = s{last};",
        "endmodule",
        "",
    ]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("libaom", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    common = args.libaom / "av1/common"
    enc = args.libaom / "av1/encoder"
    table = coefficient_table((common / "av1_txfm.c").read_text())
    modules = []
    for kind, path in (("f", enc / "av1_fwd_txfm1d.c"),
                       ("i", common / "av1_inv_txfm1d.c")):
        for width in (8, 16):
            stages = butterfly_stages(path.read_text(), kind, width)
            modules.append(emit_module(kind, width, stages, table))
    args.out.write_text("`timescale 1ns/1ps\n// Generated from pinned libaom. See generate_av1_dct.py.\n\n" + "\n".join(modules))


if __name__ == "__main__":
    main()
