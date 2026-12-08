#!/usr/bin/env python3
"""Stage shared add/subtract and remove unused routes from each AV1 DCT butterfly."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

from stage_av1_dct_ram import replace


SOURCE_SHA256 = "4d53c86453b9a48afcf5bb880ea17045e0983343b64e30f84c3dc876d9bf7634"


def candidate(original):
    if sha256(original).hexdigest() != SOURCE_SHA256:
        raise ValueError("expected the source-pinned AV1 line transform")
    source = replace(original.decode(), """        logic signed [35:0] product_a, product_b, sum;
""", """        logic signed [35:0] product_a, product_b, sum;
        operation_kind_t operation;
        logic subtract;
        value_t add_or_subtract;
""")
    source = replace(source, """            assign b_source[step] = out_coeff[ADDRESS_BITS'(OP.b)];
            assign kind[step] = OP.kind;
            assign weight_a12[step] = signed_weight(OP.cos_a, OP.neg_a, 1'b0);
            assign weight_b12[step] = signed_weight(OP.cos_b, OP.neg_b, 1'b0);
            assign weight_a13[step] = signed_weight(OP.cos_a, OP.neg_a, 1'b1);
            assign weight_b13[step] = signed_weight(OP.cos_b, OP.neg_b, 1'b1);
""", """            // COPY consumes only source A. Cosines feed the ROTATE operation.
            assign b_source[step] = OP.kind == COPY ? '0 : out_coeff[ADDRESS_BITS'(OP.b)];
            assign kind[step] = OP.kind;
            assign weight_a12[step] = OP.kind == ROTATE ? signed_weight(OP.cos_a, OP.neg_a, 1'b0) : '0;
            assign weight_b12[step] = OP.kind == ROTATE ? signed_weight(OP.cos_b, OP.neg_b, 1'b0) : '0;
            assign weight_a13[step] = OP.kind == ROTATE ? signed_weight(OP.cos_a, OP.neg_a, 1'b1) : '0;
            assign weight_b13[step] = OP.kind == ROTATE ? signed_weight(OP.cos_b, OP.neg_b, 1'b1) : '0;
""")
    source = replace(source, """        always_comb begin
            case (kind[stage])
                ADD: next_coeff[lane] = clip_butterfly(a + b);
                SUB: next_coeff[lane] = clip_butterfly(a - b);
""", """        assign operation = kind[stage];
        assign subtract = operation == SUB;
        // Preserve the existing 20-bit wrap before the inverse butterfly clips.
        assign add_or_subtract = a + (b ^ {20{subtract}}) + value_t'(subtract);
        always_comb begin
            case (operation)
                ADD, SUB: next_coeff[lane] = clip_butterfly(add_or_subtract);
""")
    return source.encode()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = candidate(args.source.read_bytes())
    with args.output.open("xb") as output:
        output.write(data)
