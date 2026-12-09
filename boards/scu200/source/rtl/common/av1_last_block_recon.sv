`timescale 1ns/1ps

// One independently processed block position. Start with the default
// 8-bit intra DC predictor at a tile corner, then predict the same position
// from its last reconstruction. An external reference surface manager
// can replace this local reference when processing a complete raster.
module av1_last_block_recon #(
    parameter int N = 16,
    localparam int INDEX_BITS = $clog2(N)
) (
    input logic clk, reset,
    input logic source_valid,
    output logic source_ready,
    input logic [8*N-1:0] source_row,
    input logic [14:0] round_dc, round_ac, quant_dc, quant_ac, dequant_dc, dequant_ac,
    output logic q_valid,
    output logic [INDEX_BITS-1:0] q_row,
    output logic [18*N-1:0] q_levels,
    output logic recon_valid,
    output logic [INDEX_BITS-1:0] recon_column,
    output logic [8*N-1:0] recon_pixels,
    output logic block_done, has_reference
);
    logic [INDEX_BITS-1:0] row_index;
    logic waiting_for_recon, engine_ready;
    logic [8*N-1:0] reference_column [0:N-1];
    logic [8*N-1:0] prediction_row;
    logic [14:0] active_round_dc, active_round_ac, active_quant_dc, active_quant_ac;
    logic [14:0] active_dequant_dc, active_dequant_ac;

    assign source_ready = !reset && !waiting_for_recon && engine_ready;
    wire input_fire = source_valid && source_ready;
    assign block_done = recon_valid && (&recon_column);

    for (genvar lane = 0; lane < N; lane++) begin : prediction
        assign prediction_row[8*lane+:8] = has_reference ?
            reference_column[lane][8*int'(row_index)+:8] : 8'd128;
    end

    recon_plane #(.N(N)) reconstruct (
        .clk, .reset, .in_valid(input_fire), .in_ready(engine_ready),
        .source_row, .prediction_row,
        .round_dc(active_round_dc), .round_ac(active_round_ac), .quant_dc(active_quant_dc),
        .quant_ac(active_quant_ac), .dequant_dc(active_dequant_dc), .dequant_ac(active_dequant_ac),
        .q_valid, .q_row, .q_levels, .out_valid(recon_valid), .out_column(recon_column),
        .reconstructed_column(recon_pixels)
    );

    always_ff @(posedge clk) begin
        if (recon_valid) reference_column[recon_column] <= recon_pixels;
        if (reset) begin
            row_index <= 0;
            waiting_for_recon <= 0;
            has_reference <= 0;
        end else begin
            if (input_fire) begin
                row_index <= row_index + 1'b1;
                if (row_index == 0) begin
                    active_round_dc <= round_dc;
                    active_round_ac <= round_ac;
                    active_quant_dc <= quant_dc;
                    active_quant_ac <= quant_ac;
                    active_dequant_dc <= dequant_dc;
                    active_dequant_ac <= dequant_ac;
                end
                if (&row_index) waiting_for_recon <= 1;
            end
            if (block_done) begin
                waiting_for_recon <= 0;
                has_reference <= 1;
            end
        end
    end
endmodule
