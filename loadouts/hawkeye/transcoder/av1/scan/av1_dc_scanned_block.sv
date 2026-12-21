// Intra DC prediction, quantized coefficient scan, and inverse reconstruction.
module av1_dc_scanned_block #(
    parameter int SIZE = 32
) (
    input  logic clk, rst,
    input  logic border_valid,
    output logic border_ready,
    input  logic [8*SIZE-1:0] top_border, left_border,
    input  logic top_available, left_available, tile_top, tile_left,
    input  logic pixel_valid,
    output logic pixel_ready,
    input  logic [31:0] samples,
    input  logic [7:0] dc_qindex, ac_qindex,
    input  logic [5:0] frequency_count,
    output logic block_active,
    output logic [7:0] prediction_dc,
    output logic recon_valid,
    input  logic recon_ready,
    output logic [4:0] recon_x, recon_y,
    output logic [31:0] recon_pixels,
    output logic recon_last,
    output logic [3:0] accepted_nonzero,
    output logic block_valid,
    input  logic block_ready,
    output logic [10:0] block_eob,
    output logic block_error,
    output logic coeff_valid,
    input  logic coeff_ready,
    output logic signed [20:0] coeff_level,
    output logic [9:0] coeff_index,
    output logic [4:0] coeff_x, coeff_y,
    output logic coeff_last
);
    logic quantized_valid, quantized_ready, quantized_last;
    logic [4:0] quantized_x, quantized_y;
    logic signed [20:0] quantized_level [0:3];

    av1_dc_transform_reconstruct #(.SIZE(SIZE), .EXPORT_COEFFICIENTS(1'b1)) reconstruction (
        .clk, .rst, .border_valid, .border_ready, .top_border, .left_border,
        .top_available, .left_available, .tile_top, .tile_left, .pixel_valid, .pixel_ready, .samples,
        .dc_qindex, .ac_qindex, .frequency_count, .block_active, .prediction_dc,
        .recon_valid, .recon_ready, .recon_x, .recon_y, .recon_pixels, .recon_last, .accepted_nonzero,
        .quantized_valid, .quantized_ready, .quantized_x, .quantized_y, .quantized_last, .quantized_level
    );
    av1_coeff_scan #(.SIZE(SIZE)) scan (
        .clk, .rst, .in_valid(quantized_valid), .in_ready(quantized_ready),
        .in_x(quantized_x), .in_y(quantized_y), .in_last(quantized_last), .in_level(quantized_level),
        .block_valid, .block_ready, .block_eob, .block_error,
        .coeff_valid, .coeff_ready, .coeff_level, .coeff_index, .coeff_x, .coeff_y, .coeff_last
    );
endmodule
