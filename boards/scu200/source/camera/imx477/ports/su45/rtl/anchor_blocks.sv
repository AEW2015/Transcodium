`timescale 1ns/1ps
// The cache lives across per-picture resets. Publish only a completed,
// accepted keyframe. Inter frames never replace slot zero in the decoder.
module anchor_blocks #(
    parameter int KEY_PERIOD=30, ANCHOR_WORDS=22*2048
) (
    input logic clk, reset, accept_last, restart,
    input logic take_block, save_block, start_plane, transfer_row, plane_done,
    input logic [1:0] plane,
    input logic [7:0] dc_pixel,
    input logic [11:0] bottom_sum,
    input logic [287:0] coeff,
    output logic key, available, busy,
    output logic [7:0] worker_dc,
    output logic [279:0] reference_levels
);
    localparam int BITS = KEY_PERIOD <= 1 ? 1 : $clog2(KEY_PERIOD);
    logic [BITS-1:0] index;
    logic [7:0] save_dc, save_u, save_v, ref_dc, ref_u, ref_v;
    logic [279:0] save_levels;
    logic [3:0] row;
    wire [279:0] levels;
    wire [7:0] dc, u, v;
    wire overflow, valid;
    assign key = index == 0;
    assign available = key || valid;
    assign worker_dc = key ? dc_pixel : plane == 0 ? ref_dc : plane == 1 ? ref_u : ref_v;

    always_ff @(posedge clk) begin
        if (reset) index <= 0;
        else if (accept_last) begin
            if (restart || overflow || index == BITS'(KEY_PERIOD-1)) index <= 0;
            else index <= index + 1'b1;
        end
        if (take_block && !key) begin
            reference_levels <= levels;
            {ref_dc,ref_u,ref_v} <= {dc,u,v};
        end
        if (start_plane && plane == 0) begin
            row <= 0;
            save_dc <= dc_pixel;
        end else if (transfer_row && plane == 0) row <= row + 1'b1;
        // Chroma is reconstructed as a constant, including clipping.
        if (plane_done && plane == 1) save_u <= bottom_sum[10:3];
        if (plane_done && plane == 2) save_v <= bottom_sum[10:3];
    end
    for (genvar r=0; r<7; r++) begin : rows
        for (genvar c=0; c<7-r; c++) begin : columns
            localparam int POS = 7*r-r*(r-1)/2+c;
            always_ff @(posedge clk)
                if (key && plane == 0 && row == r && transfer_row)
                    save_levels[POS*10+:10] <= coeff[c*18+:10];
        end
    end

    anchor_store #(.WORDS(ANCHOR_WORDS)) cache (
        .clk, .reset, .clear(accept_last), .key, .save(save_block && key),
        .save_levels, .save_dc, .save_u, .save_v, .overflow, .busy, .valid,
        .take(take_block && !key), .levels, .dc, .u, .v
    );
endmodule
