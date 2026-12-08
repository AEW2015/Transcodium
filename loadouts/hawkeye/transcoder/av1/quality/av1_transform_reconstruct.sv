// Reconstruction-stage composition for quality probes and predictor verification.
module av1_transform_reconstruct #(
    parameter int SIZE = 32
) (
    input  logic        clk, rst,
    input  logic        pixel_valid,
    output logic        pixel_ready,
    input  logic [31:0] samples, predictors,
    input  logic [7:0]  dc_qindex, ac_qindex,
    input  logic [5:0]  frequency_count,
    input  logic        prediction_valid,
    output logic        prediction_ready,
    input  logic [31:0] prediction,
    output logic        recon_valid,
    input  logic        recon_ready,
    output logic [4:0]  recon_x, recon_y,
    output logic [31:0] recon_pixels,
    output logic        recon_last,
    output logic [3:0]  accepted_nonzero
);
    logic coeff_valid, coeff_ready, unused_coeff_last;
    logic [4:0] unused_freq_x, unused_freq_y;
    logic signed [20:0] level [0:3], dequant [0:3];

    for (genvar lane = 0; lane < 4; ++lane) begin : stats
        assign accepted_nonzero[lane] = coeff_valid && coeff_ready && level[lane] != 21'sd0;
    end

    av1_transform_quantize #(.SIZE(SIZE)) encode_transform (
        .clk, .rst, .pixel_valid, .pixel_ready, .samples, .predictors, .dc_qindex, .ac_qindex, .frequency_count,
        .coeff_valid, .coeff_ready, .frequency_x(unused_freq_x), .frequency_y(unused_freq_y),
        .coeff_last(unused_coeff_last), .level, .dequant
    );
    av1_idct_square #(.SIZE(SIZE)) inverse_transform (
        .clk, .rst, .coeff_valid, .coeff_ready, .dequant, .prediction_valid, .prediction_ready, .prediction,
        .pixel_valid(recon_valid), .pixel_ready(recon_ready), .pixel_x(recon_x), .pixel_y(recon_y),
        .pixels(recon_pixels), .pixel_last(recon_last)
    );
endmodule
