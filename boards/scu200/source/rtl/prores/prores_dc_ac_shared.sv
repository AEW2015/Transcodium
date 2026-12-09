`timescale 1ns/1ps

// Byte input and raster-indexed coefficient output for the slice-plane IDCT.
// Both coefficient readers use the same bit cursor and reservoir.
module prores_dc_ac_shared #(parameter bit RETIME_WORD_DECODER = 0) (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic [2:0] log2_blocks,
    input logic in_valid, in_last,
    input logic [7:0] in_data,
    output logic in_ready,
    output logic coeff_valid,
    input logic coeff_ready,
    output logic [4:0] coeff_block,
    output logic [5:0] coeff_index,
    output logic signed [15:0] coeff_value,
    output logic status_valid,
    input logic status_ready,
    output logic [1:0] status
);
    prores_slice_entropy #(.RETIME_WORD_DECODER(RETIME_WORD_DECODER)) entropy (
        .clk, .reset, .start_valid, .log2_blocks, .start_ready,
        .in_valid, .in_last, .in_bytes(3'd1), .in_data({in_data, 24'd0}), .in_ready,
        .coeff_valid, .coeff_dc(), .coeff_ready, .coeff_block,
        .coeff_scan_index(), .coeff_raster_index(coeff_index), .coeff_run(), .coeff_value,
        .status_valid, .status_ready, .status, .dc_bits()
    );
endmodule
