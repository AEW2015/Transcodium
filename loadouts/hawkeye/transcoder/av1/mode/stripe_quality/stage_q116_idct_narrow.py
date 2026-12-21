#!/usr/bin/env python3
"""Stage the proof-gated signed 17×14 inverse DCT multiplier-port variant."""

from argparse import ArgumentParser
from pathlib import Path

from prove_q116_idct_width import LINE, RTL_PATH, proof
from replay_wide_av1_transport import replace


FULL_LINE = f"{RTL_PATH}/av1_dct_line.sv"
DATA_BITS, WEIGHT_BITS = 17, 14


def sources(project):
    widths = proof(project)["signed_bits"]
    if (widths["multiplier_inputs"] > DATA_BITS or widths["weights"] > WEIGHT_BITS or
            widths["products"] > DATA_BITS + WEIGHT_BITS or widths["sums"] > DATA_BITS + WEIGHT_BITS + 1):
        raise ValueError("q116 multiplier and sum ranges exceed the narrow variant")
    old = LINE.read_text()
    narrow = replace(old, "        logic signed [35:0] product_a, product_b, result_sum;", """        // The sealed square-core input clip and stage interval proof cover both passes.
        // Keep the control and rounding widths while targeting one dual-product DSP.
        typedef logic signed [16:0] multiplier_data_t;
        typedef logic signed [13:0] multiplier_weight_t;
        multiplier_data_t multiplier_a, multiplier_b;
        multiplier_weight_t multiplier_weight_a, multiplier_weight_b;
        logic signed [30:0] product_a, product_b;
        logic signed [31:0] product_sum;
        logic signed [35:0] result_sum;""")
    narrow = replace(narrow, """        assign product_a = operand_a * operand_weight_a;
        assign product_b = operand_b * operand_weight_b;""", """        assign multiplier_a = multiplier_data_t'(operand_a);
        assign multiplier_b = multiplier_data_t'(operand_b);
        assign multiplier_weight_a = multiplier_weight_t'(operand_weight_a);
        assign multiplier_weight_b = multiplier_weight_t'(operand_weight_b);
        assign product_a = multiplier_a * multiplier_weight_a;
        assign product_b = multiplier_b * multiplier_weight_b;
        assign product_sum = product_a + product_b;""")
    narrow = replace(narrow, "                result_sum <= product_a + product_b;",
                     "                result_sum <= 36'(product_sum);")
    old_deck = (project / FULL_LINE).read_text()
    return {FULL_LINE: replace(old_deck, old, narrow).encode()}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    files = sources(args.project)
    args.output.mkdir(mode=0o700)
    for relative, data in files.items():
        target = args.output / relative
        target.parent.mkdir(parents=True)
        target.write_bytes(data)
        print(target)
