`timescale 1ns/1ps
// One Transcodium Z transform owner, with only block storage.
// Hold the step, budget, Q and geometry constant through byte_last.
module fpv_a (
    input logic clk, reset, coarse,
    input logic [4:0] sb_end_x,sb_end_y,
    input logic [12:0] blocks,
    input logic [19:0] budget,
    input logic [15:0] rate_step,
    input logic pixel_valid,
    output logic pixel_ready,
    input logic [1:0] pixel_plane,
    input logic [10:0] pixel_x, pixel_y,
    input logic [31:0] pixel_data,
    input logic source_valid, source_good,
    output logic source_ready,
    output logic byte_valid, byte_first, byte_last, byte_abort, byte_key,
    output logic [7:0] byte_data,
    input logic byte_ready
);
    wire start, available,row_valid,invalid,complete;
    wire [1:0] plane;
    wire [127:0] pixels;
    wire [10:0] block_x, block_y;
    wire f_request,f_row,i_request,q_dc;
    wire [3:0] f_ready,f_out,i_ready,i_out,q_out;
    wire signed [17:0] f_data [0:3][0:15],i_data [0:3][0:15];
    wire signed [17:0] f_result [0:15],i_result [0:15];
    wire signed [17:0] q_level [0:7],q_dequant [0:7];
    wire [8:0] q_cutoff [0:3][0:7];
    for(genvar k=0;k<4;k++) if(k!=1) begin : idle
        for(genvar j=0;j<16;j++) begin
            assign f_data[k][j]=0;
            assign i_data[k][j]=0;
            if(j<8) assign q_cutoff[k][j]=0;
        end
    end
    strip_store fifo (
        .clk,.reset(reset || source_ready),.blocks,.pixel_valid,.pixel_ready,
        .pixel_plane,.pixel_x,.pixel_y,.pixel_data,.invalid,.complete,
        .block_x,.block_y,.block_available(available),.release_strip(1'b0),
        .start,.plane,.row_valid,.pixels
    );
    su65_shared_transforms arithmetic (
        .clk,.reset,.coarse({4{coarse}}),
        .f_request({2'b0,f_request,1'b0}),.f_row({2'b0,f_row,1'b0}),
        .f_ready,.f_data,.f_out,.f_result,
        .i_request({2'b0,i_request,1'b0}),.i_ready,.i_data,.i_out,.i_result,
        .q_cutoff,.q_dc({2'b0,q_dc,1'b0}),.q_out,.q_level,.q_dequant
    );
    su65_av1_stream #(.STREAM(1),.RATE_ENABLE(1),.KEY_PERIOD(1)) encoder (
        .coarse,.clk,.reset,.sb_end_x,.sb_end_y,.rate_step,
        .active_event(1'b1),.invalid,.complete,.available,.row_valid,.pixels,
        .block_x,.block_y,.start,.plane,.source_valid,.source_good,.source_ready,
        .byte_valid,.byte_first,.byte_last,.byte_abort,.byte_data,.byte_key,.byte_ready,
        .rate_budget_valid(1'b1),.rate_force_minimal(1'b0),.rate_tile_budget(budget),
        .f_request,.f_row,.f_data(f_data[1]),.f_ready(f_ready[1]),
        .i_request,.i_data(i_data[1]),.i_ready(i_ready[1]),
        .q_cutoff(q_cutoff[1]),.q_dc,.f_out(f_out[1]),.i_out(i_out[1]),.q_out(q_out[1]),
        .f_result,.i_result,.q_level,.q_dequant
    );
endmodule
