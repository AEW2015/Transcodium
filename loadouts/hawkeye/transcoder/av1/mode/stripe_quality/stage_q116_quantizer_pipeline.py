#!/usr/bin/env python3
"""Separate q116 quantizer product, rounding, and sign conversion."""

from argparse import ArgumentParser
from pathlib import Path

from stage_p1_q116_idct import RTL
from stage_p1_wide_av1 import sha


QUANTIZER = f"{RTL}/av1_qcoeff_square.sv"
TABLES = f"{RTL}/av1_qcoeff_tables.svh"
CONTROL_SHA = "945335827935eec7f7dfa73ef6301d7ac5b7f4ac938b369064cff9bdb6b70601"
TABLE_SHA = "1d883f78b6a8c213175e489f81caf8855cb9c4959f77a697096675f3ba4a4c3a"
BODY = """    typedef struct packed {
        logic [4:0] x, y;
        logic last;
    } position_t;
    typedef logic signed [20:0] value_t;
    position_t position [0:4];
    logic [4:0] valid;
    logic ready_a, ready_b, ready_c, ready_d, ready_e;
    wire [4:0] ready = {ready_e, ready_d, ready_c, ready_b, ready_a};

    assign ready_e = !valid[4] || out_ready;
    assign ready_d = !valid[3] || ready_e;
    assign ready_c = !valid[2] || ready_d;
    assign ready_b = !valid[1] || ready_c;
    assign ready_a = !valid[0] || ready_b;
    assign in_ready = !rst && ready_a;
    assign out_valid = !rst && valid[4];
    assign {out_x, out_y, out_last} = position[4];

    for (genvar lane = 0; lane < 4; ++lane) begin : quant_lanes
        logic [30:0] quant_entry;
        logic [20:0] magnitude, numerator_a, numerator_b, numerator_c;
        logic [20:0] lower_product_c, level_d, dequant_d;
        logic [21:0] higher_product;
        logic [20:0] higher_level, corrected_product;
        logic [19:0] reciprocal_a, quotient_b, quotient_c;
        logic [10:0] step_a, step_b, step_c;
        logic negative_a, negative_b, negative_c, negative_d, round_up;

        assign quant_entry = (lane == 0 && in_x == 0 && in_y == 0) ? DC_QUANT[dc_qindex] : AC_QUANT[ac_qindex];
        assign magnitude = in_coeff[lane][19] ? 21'(-value_t'(in_coeff[lane])) : 21'(in_coeff[lane]);
        // The reciprocal underestimates the quotient by at most one.
        // Compare the next product directly and defer signed output conversion.
        assign higher_product = {1'b0, lower_product_c} + {11'd0, step_c};
        assign higher_level = {1'b0, quotient_c} + 21'd1;
        assign round_up = {1'b0, numerator_c} >= higher_product;
        assign corrected_product = round_up ? higher_product[20:0] : lower_product_c;

        always_ff @(posedge clk) begin
            if (ready[0] && in_valid) begin
                numerator_a <= (TX32 ? magnitude << 1 : magnitude) + {11'd0, quant_entry[30:21]};
                reciprocal_a <= quant_entry[19:0];
                step_a <= quant_entry[30:20];
                negative_a <= in_coeff[lane][19];
            end
            if (ready[1] && valid[0]) begin
                quotient_b <= 20'((41'(numerator_a) * reciprocal_a) >> 21);
                numerator_b <= numerator_a;
                step_b <= step_a;
                negative_b <= negative_a;
            end
            if (ready[2] && valid[1]) begin
                lower_product_c <= 21'(quotient_b * step_b);
                quotient_c <= quotient_b;
                numerator_c <= numerator_b;
                step_c <= step_b;
                negative_c <= negative_b;
            end
            if (ready[3] && valid[2]) begin
                level_d <= round_up ? higher_level : {1'b0, quotient_c};
                dequant_d <= TX32 ? corrected_product >> 1 : corrected_product;
                negative_d <= negative_c;
            end
            if (ready[4] && valid[3]) begin
                out_level[lane] <= negative_d ? -value_t'(level_d) : value_t'(level_d);
                out_dequant[lane] <= negative_d ? -value_t'(dequant_d) : value_t'(dequant_d);
            end
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            valid <= '0;
        end else begin
            if (ready[0]) begin
                valid[0] <= in_valid;
                if (in_valid) position[0] <= '{in_x, in_y, in_last};
            end
            for (int stage = 1; stage < 5; stage++) begin
                if (ready[stage]) begin
                    valid[stage] <= valid[stage - 1];
                    if (valid[stage - 1]) position[stage] <= position[stage - 1];
                end
            end
        end
    end
endmodule
"""


def sources(project):
    data = (project / QUANTIZER).read_bytes()
    if sha(data) != CONTROL_SHA or sha((project / TABLES).read_bytes()) != TABLE_SHA:
        raise ValueError("expected the exact q116 quantizer and reciprocal tables")
    header, marker, _ = data.decode().partition("    typedef struct packed {")
    if not marker:
        raise ValueError("expected the quantizer RTL body")
    return {QUANTIZER: (header + BODY).encode()}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    candidate = sources(args.project)[QUANTIZER]
    with args.output.open("xb") as stream:
        stream.write(candidate)
    print(sha(candidate))
