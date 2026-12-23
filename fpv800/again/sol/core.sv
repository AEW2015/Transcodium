`timescale 1ns/1ps
// Test-only wrapper for the F + Sol overlay, native 854x480 @ 30. Skips PCIe.
// All prediction, rate control, coding and read/write scheduling in the FPGA.
module core(
 input logic clk,reset,key,
 input logic [7:0] code,
 input logic [3:0] cost_code,aq_mode,budget_mode,
 output logic search,search_column,entropy_mv,cdf_fire,
 output logic [20:0] search_record,entropy_record,
 output logic [3:0] pressure,
 output logic [27:0] target,
 output logic dispatch,center,padding,omit,
 output logic [15:0] budget_step,
 output logic [9:0] cdf_address,
 output logic [15:0] cdf_width,
 input logic pixel_valid,
 input logic [31:0] pixel_data,
 input logic [6:0] word_index,
 input logic [10:0] block_index,
 output logic pixel_ready,invalid,complete,drained,
 output logic byte_valid,byte_last,byte_abort,
 output logic [7:0] byte_data,
 output logic rd_fire,wr_fire,
 output logic [127:0] wr_data
);
 wire [127:0] rd_data,pixels;
 wire rd_ready,rd_valid,wr_ready,wr_valid,available,start,row_valid;
 wire [10:0] block_x,block_y;
 wire [1:0] plane;
 assign rd_fire=rd_ready&&rd_valid;
 assign wr_fire=wr_ready&&wr_valid;
 wire [3:0] selected;
 wire [15:0] baseline_sad,best_sad,selected_sad;
 wire [127:0] src_row;
 wire src_valid,src_ready;
 wire motion_enable=code!=8'hff;
 wire [3:0] rate_hint;
 logic [7:0] gain;
 always_ff @(posedge clk)
   gain <= (code[6:0]==0 ? 8'd2 : {1'b0,code[6:0]}-8'd1)
         + (code[7] ? {3'b0,rate_hint,1'b0} : 8'b0);
 motion_last memory(.clk,.frame_reset(reset),.key,.small_frame(1'b0),
   .motion_enable,.min_gain_per_sample(gain),.cost_code,.rate_hint,.src_valid,.src_ready,.src_row,
   .selected,.baseline_sad,.best_sad,.selected_sad,
   .rd_ready,.wr_valid,.wr_data,.rd_data,.rd_valid,.wr_ready,.drained);
 strip_store source(.motion_enable(motion_enable&&!key),.src_valid,.src_ready,.src_row,
   .clk,.reset,.blocks(13'd1792),.pixel_valid,.pixel_ready,.pixel_data,
   .pixel_plane(word_index<64?2'd0:word_index<80?2'd1:2'd2),
   .pixel_x({4'd0,word_index}),.pixel_y(block_index),.invalid,.complete,
   .block_x,.block_y,.block_available(available),.release_strip(1'b0),
   .start,.plane,.row_valid,.pixels);
 fpv_last lane (.aq_mode,.rate_hint,.selected,.clk,.reset,.key,.coarse(1'b1),
   .sb_x_last(5'd13),.sb_y_last(5'd7),.step_q12(16'd7163),.budget(16'd3269),
   .rd_data,.rd_valid,.rd_ready,.wr_data,.wr_valid,.wr_ready,.pixels,.start,
   .row_valid,.plane,.block_x,.block_y,.available,.source_good(complete),
   .source_valid(complete),.byte_ready(1'b1),.byte_valid,.byte_last,.byte_abort,.byte_data);
 // Verification only. Observe final accepted syntax, including queued
 // blocks, and actual CDF interval widths from the arithmetic coder.
 `define S memory.cache.sad
 `define M lane.encoder.syntax.motion
 `define C lane.encoder.syntax.entropy.lane
 assign search=`S.result_valid && `S.result_ready;
 assign search_column=`S.ref_valid && `S.ref_ready;
 assign search_record={`S.x,`S.y[4:0],`S.have_two,`S.near_new,`S.pred,`S.selected};
 assign pressure=`S.pressure_q;
 assign entropy_mv=`M.valid && `M.ready && `M.last;
 assign entropy_record={`M.bx,`M.by[4:0],`M.have_two,`M.near_new,`M.pred,`M.mv};
 always_ff @(posedge clk) if(`C.in_valid && `C.in_ready) cdf_address<=`C.in_address;
 assign cdf_fire=`C.cdf_valid && `C.writer_ready;
 assign cdf_width=`C.fl-`C.fh;
 assign target=lane.encoder.target;
 assign dispatch=lane.encoder.dispatch&&lane.encoder.queue_ready;
 assign center=lane.encoder.aq_center;
 assign padding=lane.encoder.aq_padding;
 assign omit=lane.encoder.omit_padding;
 assign budget_step=lane.encoder.aq_step;
endmodule
