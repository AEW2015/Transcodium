`timescale 1ns/1ps
// Native source interface. Each start requires 16 luma rows or one chroma mean.
// Frame controls remain stable until the terminal byte transfers.
module fpv_last (
    output wire [3:0] rate_hint,
    input logic [3:0] aq_mode,
    input logic [3:0] selected,
    input logic clk, reset, key, coarse,
    input logic [4:0] sb_x_last, sb_y_last,
    input logic [15:0] step_q12, budget,
    input logic [127:0] rd_data, pixels,
    input logic rd_valid, wr_ready, row_valid, byte_ready, available, source_good, source_valid,
    output logic rd_ready, wr_valid,
    output logic [127:0] wr_data,
    output logic [10:0] block_x, block_y,
    output logic start, byte_valid, byte_last, byte_abort,
    output logic [1:0] plane,
    output logic [7:0] byte_data
);
    wire f_request, f_row, i_request, q_dc;
    wire signed [17:0] f_data [0:15], i_data [0:15];
    wire signed [17:0] f_result [0:15], i_result [0:15];
    wire signed [17:0] q_level [0:7], q_dequant [0:7];
    wire [8:0] q_cutoff [0:7];
    wire [3:0] f_ready, f_out, i_ready, i_out, q_out;
    wire signed [17:0] fs [0:3][0:15], isam [0:3][0:15];
    wire [8:0] cut [0:3][0:7];
    for (genvar s=0; s<4; s++) begin
        for (genvar j=0; j<16; j++) begin
            assign fs[s][j] = s==1 ? f_data[j] : 0;
            assign isam[s][j] = s==1 ? i_data[j] : 0;
        end
        for (genvar j=0; j<8; j++) assign cut[s][j] = s==1 ? q_cutoff[j] : 0;
    end
    su65_shared_transforms arithmetic (
        .clk, .reset, .coarse({2'b0,coarse,1'b0}), .f_request({2'b0,f_request,1'b0}),
        .f_row({2'b0,f_row,1'b0}), .f_data(fs), .f_ready, .f_out, .f_result,
        .i_request({2'b0,i_request,1'b0}), .i_data(isam), .i_ready, .i_out, .i_result,
        .q_cutoff(cut), .q_dc({2'b0,q_dc,1'b0}), .q_out, .q_level, .q_dequant);
    last_stream encoder (.aq_mode,.rate_hint,.selected,
        .clk, .reset, .key, .coarse, .sb_x_last, .sb_y_last, .step_q12,
        .rd_data, .rd_ready, .rd_valid, .wr_data, .wr_ready, .wr_valid,
        .f_request, .f_row, .f_data, .f_ready(f_ready[1]), .f_out(f_out[1]), .f_result,
        .i_request, .i_data, .i_ready(i_ready[1]), .i_out(i_out[1]), .i_result,
        .q_cutoff, .q_dc, .q_out(q_out[1]), .q_level, .q_dequant,
        .active_event(1'b1), .invalid(1'b0), .complete(1'b1), .available,
        .row_valid, .pixels, .block_x, .block_y, .start, .plane, .source_valid,
        .source_good, .source_ready(), .byte_key(), .byte_first(), .byte_abort,
        .byte_data, .byte_ready, .byte_valid, .byte_last, .rate_budget_valid(1'b1),
        .rate_tile_budget({4'b0,budget}), .rate_force_minimal(1'b0));
endmodule
