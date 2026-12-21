// Experimental two independent slice encoders with bounded ordered NAL staging.
// Slice 1 stalls safely when its 64 KiB staging FIFO is full.
module p4v2_dual_slice_encoder #(
 parameter string HEADER0="codec-rtl/dual-slice-header0.hex",
 parameter string HEADER1="codec-rtl/dual-slice-header1.hex"
)(
 input logic clk,reset,start_valid,output logic start_ready,
 input logic [1:0] pixel_valid,output logic [1:0] pixel_ready,input logic [1:0][31:0] pixels,
 output logic byte_valid,input logic byte_ready,output logic [31:0] byte_data,output logic [2:0] byte_count,output logic byte_last
);
 logic [1:0] lane_start_ready,lane_valid,lane_ready,lane_last;logic [1:0][7:0] lane_byte;
 logic start,slice0_done,queue_valid,queue_ready,queue_in_ready,pack_ready,raw_valid,raw_last;logic [8:0] queue_data;logic [16:0] queue_used;
 assign start_ready=!reset&&(&lane_start_ready)&&queue_used==0&&byte_count==0;
 assign start=start_valid&&start_ready;
 for(genvar lane=0;lane<2;lane++)begin:encoders
  localparam int HEIGHT=lane==0?46:22,HEADER_BYTES=lane==0?93:10;
  localparam string HEADER_FILE=lane==0?HEADER0:HEADER1;
  p4v2_hevc_intra_residual_encoder #(.CTUS_WIDE(120),.CTUS_HIGH(HEIGHT),.QP(24),.SAMPLE_BYTES(4),.HEADER_BYTES(HEADER_BYTES),.HEADER_FILE(HEADER_FILE)) encoder(
   .clk,.reset,.start_valid(start),.start_ready(lane_start_ready[lane]),.sample_valid(pixel_valid[lane]),.sample_ready(pixel_ready[lane]),.sample_data(pixels[lane]),
   .byte_valid(lane_valid[lane]),.byte_ready(lane_ready[lane]),.byte_data(lane_byte[lane]),.byte_last(lane_last[lane]));
 end
 p4v2_scaled_sync_fifo #(.WIDTH(9),.DEPTH(65536)) slice1_staging(
  .clk,.rst(reset),.flush(start),.in_valid(lane_valid[1]),.in_ready(queue_in_ready),.in_data({lane_last[1],lane_byte[1]}),
  .out_valid(queue_valid),.out_ready(queue_ready),.out_data(queue_data),.used(queue_used));
 assign lane_ready[1]=queue_in_ready;
 assign byte_valid=!reset&&(byte_count==4||byte_last);
 assign pack_ready=!reset&&(!byte_valid||byte_ready);
 assign lane_ready[0]=!slice0_done&&pack_ready;
 assign queue_ready=slice0_done&&pack_ready;
 assign raw_valid=slice0_done?queue_valid:lane_valid[0];
 assign raw_last=slice0_done&&queue_data[8];
 always_ff @(posedge clk)begin
  if(reset)begin slice0_done<=0;byte_count<=0;byte_data<=0;byte_last<=0;end
  else begin
   if(start)slice0_done<=0;
   if(lane_valid[0]&&lane_ready[0]&&lane_last[0])slice0_done<=1;
   if(byte_valid&&byte_ready)begin
    byte_count<=raw_valid?3'd1:3'd0;
    byte_data<=raw_valid?{24'd0,(slice0_done?queue_data[7:0]:lane_byte[0])}:32'd0;
    byte_last<=raw_valid&&raw_last;
   end else if(raw_valid&&pack_ready)begin
    byte_data[8*byte_count+:8]<=slice0_done?queue_data[7:0]:lane_byte[0];
    byte_count<=byte_count+1'b1;
    byte_last<=raw_last;
   end
  end
 end
endmodule
