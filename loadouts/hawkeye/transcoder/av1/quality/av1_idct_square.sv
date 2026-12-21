// Reference 8-bit inverse DCT_DCT. Predictors are supplied at output time in raster order.
module av1_idct_square #(
    parameter int SIZE = 32
) (
    input  logic        clk, rst,
    input  logic        coeff_valid,
    output logic        coeff_ready,
    input  logic signed [20:0] dequant [0:3],
    input  logic        prediction_valid,
    output logic        prediction_ready,
    input  logic [31:0] prediction,
    output logic        pixel_valid,
    input  logic        pixel_ready,
    output logic [4:0]  pixel_y, pixel_x,
    output logic [31:0] pixels,
    output logic        pixel_last
);
    logic residual_valid, residual_last;
    logic signed [19:0] residual [0:3];

    assign pixel_valid = residual_valid && prediction_valid;
    assign pixel_last = pixel_valid && residual_last;
    assign prediction_ready = residual_valid && pixel_ready;

    for (genvar lane = 0; lane < 4; ++lane) begin : reconstruction
        logic signed [19:0] sample;
        assign sample = residual[lane] + $signed({12'd0, prediction[8*lane +: 8]});
        assign pixels[8*lane +: 8] = sample < 0 ? 8'd0 : sample > 20'sd255 ? 8'd255 : sample[7:0];
    end

    av1_dct_square_core #(.SIZE(SIZE), .INVERSE(1'b1)) core (
        .clk, .rst, .in_valid(coeff_valid), .in_ready(coeff_ready), .in_data(dequant),
        .out_valid(residual_valid), .out_ready(prediction_valid && pixel_ready),
        .out_y(pixel_y), .out_x(pixel_x), .out_data(residual), .out_last(residual_last)
    );
endmodule
