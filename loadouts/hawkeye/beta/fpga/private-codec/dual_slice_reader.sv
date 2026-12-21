// Two row-window readers share one same-ID, in-order AXI response stream.
// Reset must be coordinated with the downstream fabric as in the base model.
module p4v2_dual_slice_reader (
 input logic clk,reset,cmd_valid,output logic cmd_ready,input logic [32:0] luma_base,chroma_base,
 output logic arvalid,input logic arready,output logic [32:0] araddr,
 input logic rvalid,output logic rready,input logic rlast,input logic [1:0] rresp,input logic [255:0] rdata,
 output logic [1:0] sample_valid,input logic [1:0] sample_ready,output logic [1:0][31:0] sample_data,output logic [1:0] sample_last,
 output logic done_valid,input logic done_ready,output logic [21:0] done_bytes,output logic [7:0] done_status,output logic early_error
);
 logic active,report,start;logic [1:0] reader_ready,rv,rr,dv,seen,request_valid,request_ready,response_valid,raw_valid,raw_ready,raw_last;
 logic [1:0][31:0] raw_data;
 logic [1:0][63:0] request_addr;logic [63:0] shared_addr;logic [1:0][1:0] reader_status;
 logic [1:0][31:0] req_tag,rsp_tag;logic [1:0][258:0] rsp_payload;
 logic [23:0] issue_seq[2],retire_seq[2];logic port_error;
 assign cmd_ready=!reset&&!active&&!report&&(&reader_ready);
 assign start=cmd_valid&&cmd_ready;
 assign done_valid=!reset&&report;
 for(genvar lane=0;lane<2;lane++)begin:lanes
  localparam int LO=lane==0?0:46,HI=lane==0?46:68;
  p4v2_nv12_slice_reader #(.START_BAND(LO),.END_BAND(HI),.READ_WINDOW(8)) reader(
   .clk,.reset,.cmd_valid(start),.cmd_ready(reader_ready[lane]),.luma_base({31'd0,luma_base}),.chroma_base({31'd0,chroma_base}),
   .arvalid(request_valid[lane]),.arready(request_ready[lane]),.araddr(request_addr[lane]),
   .rvalid(rv[lane]),.rready(rr[lane]),.rlast(rsp_payload[lane][258]),.rresp(rsp_payload[lane][257:256]),.rdata(rsp_payload[lane][255:0]),
   .sample_valid(raw_valid[lane]),.sample_ready(raw_ready[lane]),.sample_data(raw_data[lane]),.sample_last(raw_last[lane]),
   .done_valid(dv[lane]),.done_ready(1'b1),.done_status(reader_status[lane]));
  assign rv[lane]=response_valid[lane];
  assign sample_valid[lane]=raw_valid[lane];
  assign raw_ready[lane]=sample_ready[lane];
  assign sample_data[lane]=raw_data[lane];
  assign sample_last[lane]=raw_last[lane];
  assign req_tag[lane]={8'(lane+81),issue_seq[lane]};
  always_ff @(posedge clk)begin
   if(reset||start)begin issue_seq[lane]<=0;retire_seq[lane]<=0;end
   else begin
    if(request_valid[lane]&&request_ready[lane])issue_seq[lane]<=issue_seq[lane]+1'b1;
    if(rv[lane]&&rr[lane]&&rsp_payload[lane][258])retire_seq[lane]<=retire_seq[lane]+1'b1;
   end
  end
 end
 p4v2_slice_read_arbiter #(.DEPTH(16),.TAG_WIDTH(32),.DATA_WIDTH(259)) arb(
  .clk,.reset,.req_valid(request_valid),.req_ready(request_ready),.req_addr(request_addr),.req_tag,
  .mem_req_valid(arvalid),.mem_req_ready(arready),.mem_req_addr(shared_addr),
  .mem_rsp_valid(rvalid),.mem_rsp_ready(rready),.mem_rsp_data({rlast,rresp,rdata}),.mem_rsp_last(rlast),
  .rsp_valid(response_valid),.rsp_ready(rr),.rsp_tag,.rsp_data(rsp_payload));
 assign araddr=shared_addr[32:0];
 always_ff @(posedge clk)begin
  if(reset)begin active<=0;report<=0;seen<=0;done_bytes<=0;done_status<=0;port_error<=0;early_error<=0;end
  else begin
   if(start)begin active<=1;report<=0;seen<=0;done_bytes<=0;done_status<=0;port_error<=0;early_error<=0;end
   if(active)begin
    if(rvalid && rready && (!rlast || rresp!=0))early_error<=1;
    case ({sample_valid[1]&&sample_ready[1],sample_valid[0]&&sample_ready[0]})
      2'b01,2'b10:done_bytes<=done_bytes+22'd4;
      2'b11:done_bytes<=done_bytes+22'd8;
      default:;
    endcase
    for(int i=0;i<2;i++)begin
     if(dv[i])begin seen[i]<=1;if(reader_status[i]!=0)done_status<={6'd0,reader_status[i]}; end
     if(rv[i]&&rr[i]&&rsp_tag[i]!={8'(i+81),retire_seq[i]})begin port_error<=1;early_error<=1;end
    end
    if((&seen)&&arb.count==0&&response_valid==0)begin active<=0;report<=1;if(port_error)done_status<=8'hf1;end
   end
   if(done_valid&&done_ready)report<=0;
  end
 end
endmodule
