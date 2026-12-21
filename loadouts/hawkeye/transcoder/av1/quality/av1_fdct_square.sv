// Reference 8-bit AV1 DCT_DCT with runtime pixel-minus-predictor residuals.
// Four packed lanes, oldest sample in the low byte. Blocks and frequencies are row-major.
module av1_fdct_square #(
    parameter int SIZE = 32
) (
    input  logic        clk, rst,
    input  logic        pixel_valid,
    output logic        pixel_ready,
    input  logic [31:0] samples, predictors,
    output logic        coeff_valid,
    input  logic        coeff_ready,
    output logic [4:0]  frequency_y, frequency_x,
    output logic signed [19:0] coeff [0:3],
    output logic        coeff_last
);
    logic signed [20:0] residual [0:3];

    for (genvar lane = 0; lane < 4; ++lane) begin : input_lanes
        assign residual[lane] = 21'({1'b0, samples[8*lane +: 8]}) -
                                21'({1'b0, predictors[8*lane +: 8]});
    end

    av1_dct_square_core #(.SIZE(SIZE)) core (
        .clk, .rst, .in_valid(pixel_valid), .in_ready(pixel_ready), .in_data(residual),
        .out_valid(coeff_valid), .out_ready(coeff_ready), .out_y(frequency_y), .out_x(frequency_x),
        .out_data(coeff), .out_last(coeff_last)
    );
endmodule
