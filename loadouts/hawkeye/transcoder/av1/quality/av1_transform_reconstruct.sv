// Reconstruction-stage composition for quality probes and predictor verification.
module av1_transform_reconstruct #(
    parameter int SIZE = 32,
    parameter bit EXPORT_COEFFICIENTS = 1'b0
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
    output logic [3:0]  accepted_nonzero,
    output logic        quantized_valid,
    input  logic        quantized_ready,
    output logic [4:0]  quantized_x, quantized_y,
    output logic        quantized_last,
    output logic signed [20:0] quantized_level [0:3]
);
    logic coeff_valid, coeff_ready, inverse_valid, inverse_ready;
    logic signed [20:0] dequant [0:3];

    if (EXPORT_COEFFICIENTS) begin : fanout
        logic inverse_sent, quantized_sent;
        assign inverse_valid = coeff_valid && !inverse_sent;
        assign quantized_valid = coeff_valid && !quantized_sent;
        assign coeff_ready = (inverse_sent || inverse_ready) && (quantized_sent || quantized_ready);

        always_ff @(posedge clk) begin
            if (rst || (coeff_valid && coeff_ready)) begin
                inverse_sent <= 0;
                quantized_sent <= 0;
            end else begin
                if (inverse_valid && inverse_ready) inverse_sent <= 1;
                if (quantized_valid && quantized_ready) quantized_sent <= 1;
            end
        end
    end else begin : inverse_only
        assign inverse_valid = coeff_valid;
        assign coeff_ready = inverse_ready;
        assign quantized_valid = 0;
    end

    for (genvar lane = 0; lane < 4; ++lane) begin : stats
        assign accepted_nonzero[lane] = coeff_valid && coeff_ready && quantized_level[lane] != 21'sd0;
    end

    av1_transform_quantize #(.SIZE(SIZE)) encode_transform (
        .clk, .rst, .pixel_valid, .pixel_ready, .samples, .predictors, .dc_qindex, .ac_qindex, .frequency_count,
        .coeff_valid, .coeff_ready, .frequency_x(quantized_x), .frequency_y(quantized_y),
        .coeff_last(quantized_last), .level(quantized_level), .dequant
    );
    av1_idct_square #(.SIZE(SIZE)) inverse_transform (
        .clk, .rst, .coeff_valid(inverse_valid), .coeff_ready(inverse_ready), .dequant,
        .prediction_valid, .prediction_ready, .prediction,
        .pixel_valid(recon_valid), .pixel_ready(recon_ready), .pixel_x(recon_x), .pixel_y(recon_y),
        .pixels(recon_pixels), .pixel_last(recon_last)
    );
endmodule
