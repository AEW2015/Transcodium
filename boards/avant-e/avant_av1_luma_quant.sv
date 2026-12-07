`timescale 1ns/1ps
// SPDX-License-Identifier: 0BSD
// Quantize eight luma DCT frequencies per beat at the development qindices.
// DC has its own prediction residual and is left to that stage.
module avant_av1_luma_quant (
    input  logic clk, reset,
    input  logic [7:0] qindex,
    output logic qindex_supported,
    input  logic in_valid,
    output logic in_ready,
    input  logic [5:0] in_tile_x, in_tile_y,
    input  logic [2:0] in_frequency_y,
    input  logic [111:0] in_coefficients,
    output logic out_valid,
    input  logic out_ready,
    output logic [5:0] out_tile_x, out_tile_y,
    output logic [2:0] out_frequency_y,
    output logic [71:0] out_levels
);
    logic [14:0] reciprocal;
    logic [21:0] bias;
    logic [4:0] shift, saved_shift;
    logic [21:0] saved_bias;
    always_comb begin
        // For every magnitude through 8192, these constants implement
        // floor((8 * magnitude + ac_step / 2) / ac_step) without a divider.
        qindex_supported = 1;
        case (qindex)
            166: {reciprocal, bias, shift} = {15'd3075, 22'd65536, 5'd17};
            170: {reciprocal, bias, shift} = {15'd2865, 22'd65536, 5'd17};
            225: {reciprocal, bias, shift} = {15'd511, 22'd32768, 5'd16};
            228: {reciprocal, bias, shift} = {15'd30869, 22'd2097152, 5'd22};
            230: {reciprocal, bias, shift} = {15'd3715, 22'd262356, 5'd19};
            default: begin
                {reciprocal, bias, shift} = '0;
                qindex_supported = 0;
            end
        endcase
    end

    assign in_ready = !reset && (!out_valid || out_ready);
    always_ff @(posedge clk) begin
        if (reset) begin
            out_valid <= 0;
        end else if (in_ready) begin
            out_valid <= in_valid;
            if (in_valid) begin
                out_tile_x <= in_tile_x;
                out_tile_y <= in_tile_y;
                out_frequency_y <= in_frequency_y;
                saved_bias <= bias;
                saved_shift <= shift;
            end
        end
    end

    for (genvar lane = 0; lane < 8; lane++) begin : frequency
        wire [13:0] coefficient = in_coefficients[14*lane+:14];
        wire [13:0] magnitude = coefficient[13] ? -coefficient : coefficient;
        logic [28:0] product;
        logic negative;
        always_ff @(posedge clk) begin
            if (in_ready && in_valid) begin
                product <= magnitude * reciprocal;
                negative <= coefficient[13];
            end
        end
        wire [8:0] rounded = 9'((product + 29'(saved_bias)) >> saved_shift);
        assign out_levels[9*lane+:9] = (lane == 0 && out_frequency_y == 0)
            ? 9'd0 : (negative ? -rounded : rounded);
    end
endmodule
