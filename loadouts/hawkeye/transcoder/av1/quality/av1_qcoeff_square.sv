// Nearest-level scalar quantizer and standard 8-bit AV1 dequantization.
// Coordinates are natural frequency order, with four consecutive x lanes.
module av1_qcoeff_square #(
    parameter bit TX32 = 1'b1
) (
    input  logic        clk, rst,
    input  logic        in_valid,
    output logic        in_ready,
    input  logic [4:0]  in_x, in_y,
    input  logic        in_last,
    input  logic [7:0]  dc_qindex, ac_qindex,
    input  logic signed [19:0] in_coeff [0:3],
    output logic        out_valid,
    input  logic        out_ready,
    output logic [4:0]  out_x, out_y,
    output logic        out_last,
    output logic signed [20:0] out_level [0:3],
    output logic signed [20:0] out_dequant [0:3]
);
    `include "av1_qcoeff_tables.svh"

    typedef struct packed {
        logic [4:0] x, y;
        logic last;
    } position_t;
    typedef logic signed [20:0] value_t;
    position_t position_a, position_b, position_c;
    logic valid_a, valid_b, valid_c, ready_a, ready_b, ready_c;

    assign ready_c = !valid_c || out_ready;
    assign ready_b = !valid_b || ready_c;
    assign ready_a = !valid_a || ready_b;
    assign in_ready = !rst && ready_a;
    assign out_valid = !rst && valid_c;
    assign {out_x, out_y, out_last} = position_c;

    for (genvar lane = 0; lane < 4; ++lane) begin : quant_lanes
        logic [30:0] quant_entry;
        logic [20:0] magnitude, numerator_a, numerator_b, lower_product, corrected_product, level;
        logic [19:0] reciprocal_a, quotient_b;
        logic [10:0] step_a, step_b;
        logic negative_a, negative_b, round_up;

        assign quant_entry = (lane == 0 && in_x == 0 && in_y == 0) ? DC_QUANT[dc_qindex] : AC_QUANT[ac_qindex];
        assign magnitude = in_coeff[lane][19] ? 21'(-value_t'(in_coeff[lane])) : 21'(in_coeff[lane]);
        assign lower_product = 21'(quotient_b * step_b);
        // The reciprocal was rounded down. Since numerator < 2^21, its
        // quotient is exact or low by one. The remainder resolves the tie.
        assign round_up = numerator_b - lower_product >= {10'd0, step_b};
        assign corrected_product = lower_product + (round_up ? {10'd0, step_b} : 21'd0);
        assign level = {1'b0, quotient_b} + 21'(round_up);

        always_ff @(posedge clk) begin
            if (ready_a && in_valid) begin
                numerator_a <= (TX32 ? magnitude << 1 : magnitude) + {11'd0, quant_entry[30:21]};
                reciprocal_a <= quant_entry[19:0];
                step_a <= quant_entry[30:20];
                negative_a <= in_coeff[lane][19];
            end
            if (ready_b && valid_a) begin
                quotient_b <= 20'((41'(numerator_a) * reciprocal_a) >> 21);
                numerator_b <= numerator_a;
                step_b <= step_a;
                negative_b <= negative_a;
            end
            if (ready_c && valid_b) begin
                out_level[lane] <= negative_b ? -value_t'(level) : value_t'(level);
                out_dequant[lane] <= negative_b ? -value_t'(TX32 ? corrected_product >> 1 : corrected_product) :
                                                   value_t'(TX32 ? corrected_product >> 1 : corrected_product);
            end
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            valid_a <= 1'b0;
            valid_b <= 1'b0;
            valid_c <= 1'b0;
        end else begin
            if (ready_a) begin
                valid_a <= in_valid;
                if (in_valid) position_a <= '{in_x, in_y, in_last};
            end
            if (ready_b) begin
                valid_b <= valid_a;
                if (valid_a) position_b <= position_a;
            end
            if (ready_c) begin
                valid_c <= valid_b;
                if (valid_b) position_c <= position_b;
            end
        end
    end
endmodule
