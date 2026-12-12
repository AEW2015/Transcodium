`timescale 1ns/1ps
module tb;
reg clk=0, reset=1, quiesce=0, requester_abandoned=0, result_store_idle=0; always #5 clk=~clk;
reg job_valid=0,job_slot=0; reg [63:0] job_destination=0; reg [31:0] job_capacity=512;
reg raw_desc_valid=0,raw_desc_slot=0; wire raw_desc_ready; reg [63:0] raw_desc_base=64'h1000,raw_desc_frame_id=55;
wire raw_release_valid,raw_release_slot,raw_release_good; wire [63:0] raw_release_frame_id; reg raw_release_ready=1;
wire raw_cmd_valid,raw_cmd_ready,raw_abort; wire [63:0] raw_cmd_base,raw_cmd_id;
wire raw_data_valid,raw_data_last,raw_data_ready; wire [255:0] raw_data; wire [31:0] raw_data_keep; wire [63:0] raw_data_id;
wire raw_cancel_valid,raw_cancel_ack,raw_status_valid,raw_status_good,raw_status_ready; wire [63:0] raw_status_id;
reg output_valid=0,output_slot=0,output_done_ready=1; reg [63:0] output_destination=0; reg [31:0] output_bytes=416;
wire output_ready,output_done,output_done_slot; wire [7:0] output_status; wire [31:0] output_transferred;
wire drain_open_valid,drain_open_slot; reg drain_open_ready=1; wire [31:0] drain_open_bytes;
reg drain_valid=0,drain_last=1; reg [255:0] drain_data=0; reg [31:0] drain_keep='1; wire drain_ready;
reg drain_done=0,drain_done_slot=0; reg [7:0] drain_status=0; wire drain_done_ready;
wire tx_request_valid,tx_request_slot,tx_request_ready; wire [63:0] tx_request_address; wire [31:0] tx_request_bytes;
wire tx_beat_valid,tx_beat_last,tx_store_failed,tx_beat_ready; wire [255:0] tx_beat_data; wire [31:0] tx_beat_keep;
wire tx_fence_valid,tx_fence_slot,tx_fence_ready; wire [7:0] tx_fence_status; wire [31:0] tx_fence_bytes;
wire idle,fault; wire [255:0] rq_data; wire [61:0] rq_user; wire [7:0] rq_keep; wire rq_valid,rq_last;
wire rq_ready; reg [255:0] rc_data=0; reg [42:0] rc_user=0; reg rc_valid=0; wire rc_pending;
wire arvalid,rready; reg arready=1,rvalid=0,rlast=0; wire [63:0] araddr; wire [7:0] arlen; reg [255:0] rdata=0;
integer cycles=0, rem=0, write_heads=0; reg [63:0] addr; reg [7:0] host[0:8191]; reg expect_bad=0; reg has_write=0; reg [127:0] first_half; integer write_addr=0, fences=0, releases=0;
assign rq_ready=(cycles%3!=0) && !rc_valid;
cam5_overlap_control #(.RAW_BYTES(384), .SOURCE0(64'h1000), .SOURCE1(64'h1000)) ctl(.*);
i420_source_dma_reader #(.WIDTH(64),.HEIGHT(4),.Y_PITCH(96),.C_PITCH(64),.MAX_BURST(4)) reader (
 .clk,.reset,.cmd_valid(raw_cmd_valid),.cmd_ready(raw_cmd_ready),.cmd_base(raw_cmd_base),.cmd_id(raw_cmd_id),.abort(raw_abort),
 .arvalid,.arready,.araddr,.arlen,.rvalid,.rready,.rdata,.rlast,.rresp(2'b0),
 .out_valid(raw_data_valid),.out_ready(raw_data_ready),.out_data(raw_data),.out_keep(raw_data_keep),.out_last(raw_data_last),.out_id(raw_data_id),
 .cancel_valid(raw_cancel_valid),.cancel_ack(raw_cancel_ack),.status_valid(raw_status_valid),.status_ready(raw_status_ready),.status_good(raw_status_good),.status_id(raw_status_id));
queued_packet_requester requester (
 .clk,.rst(reset),.stop_admission(quiesce),.requester_idle(),.rc_pending,
 .rx_request_valid(1'b0),.rx_request_slot(1'b0),.rx_request_ready(),.rx_request_address(64'b0),.rx_request_bytes(32'b0),
 .rx_beat_valid(),.rx_beat_last(),.rx_beat_ready(1'b0),.rx_beat_data(),.rx_beat_keep(),.rx_done_valid(),.rx_done_slot(),.rx_done_ready(1'b1),.rx_status(),.rx_transferred_bytes(),
 .tx_request_valid,.tx_request_slot,.tx_request_ready,.tx_request_address,.tx_request_bytes,
 .tx_beat_valid,.tx_beat_last,.tx_store_failed,.tx_beat_ready,.tx_beat_data,.tx_beat_keep,
 .tx_fence_valid,.tx_fence_slot,.tx_fence_ready,.tx_fence_status,.tx_transferred_bytes(tx_fence_bytes),
 .rq_data,.rq_user,.rq_keep,.rq_valid,.rq_last,.rq_ready,.rc_data,.rc_user,.rc_valid,
 .telemetry_rx_rq_valid(),.telemetry_rx_rc_beat(),.telemetry_rx_rc_terminal());
always @(posedge clk) begin
 cycles<=cycles+1; rc_valid<=0;
 if(cycles<200 && (raw_desc_valid || raw_release_valid || output_valid || output_done)) $display("cy=%0d state=%d desc=%b ready=%b rel=%b output=%b ordy=%b done=%b",cycles,ctl.state,raw_desc_valid,raw_desc_ready,raw_release_valid,output_valid,output_ready,output_done);
 if(arvalid && arready) begin if(rem!=0 || rvalid) $fatal(1,"overlap AXI"); rem<=arlen+1; addr<=araddr; end
 if(!rvalid && rem!=0 && cycles%5!=0) begin for(integer i=0;i<32;i++) rdata[i*8+:8]<=8'(addr+i); rlast<=rem==1; rvalid<=1; end
 if(rvalid && rready) begin rvalid<=0; rem<=rem-1; addr<=addr+32; end
 if(raw_release_valid && raw_release_ready) begin if(!raw_release_good && !quiesce && !expect_bad) $fatal(1,"bad raw release"); releases<=releases+1; end
 if(rq_valid && rq_ready) begin
  if(has_write) begin
   if(!rq_last || rq_keep!=8'h0f) $fatal(1,"bad write tail");
   for(integer i=0;i<16;i++) begin host[write_addr+i]<=first_half[i*8+:8]; host[write_addr+16+i]<=rq_data[i*8+:8]; end
   has_write<=0;
  end else if(rq_data[78:75]==1) begin
   if(rq_last || rq_keep!=8'hff) $fatal(1,"bad write header");
   first_half<=rq_data[255:128]; write_addr<=int'(rq_data[63:0]); has_write<=1; write_heads<=write_heads+1;
  end else begin
   if(rq_data[74:64]!=1 || rq_data[63:0]!=write_addr) $fatal(1,"bad fence");
   fences<=fences+1; rc_data<=0; rc_data[11:0]<=12'(write_addr); rc_data[28:16]<=4;
   rc_data[30]<=1; rc_data[42:32]<=1; rc_data[71:64]<=rq_data[103:96];
   for(integer i=0;i<4;i++) rc_data[96+8*i+:8]<=host[write_addr+i];
   rc_user<=43'h01d_0000_f000; rc_valid<=1;
  end
 end
 if(cycles>100000) $fatal(1,"watchdog state=%d",ctl.state);
end
always @(posedge clk) begin
 if(drain_open_valid && drain_open_ready) begin drain_valid<=1; for(integer i=0;i<32;i++) drain_data[i*8+:8]<=8'hc0+i; end
 if(drain_valid && drain_ready) begin drain_valid<=0; drain_done<=1; drain_done_slot<=drain_open_slot; end
 if(drain_done && drain_done_ready) drain_done<=0;
end
task tick; @(negedge clk); endtask
 task run_job(input bit s,input integer dest,input integer id);
  job_slot=s;job_destination=dest; job_valid=1;tick();job_valid=0;
  raw_desc_slot=s;raw_desc_frame_id=id;raw_desc_valid=1;
  #1; wait(raw_desc_ready); tick(); raw_desc_valid=0; $display("desc accepted %d at %d",s,cycles);
  wait(releases > s); tick();
  output_slot=s; output_destination=dest; output_valid=1;
  #1; wait(output_ready); tick(); output_valid=0;
  wait(output_done); if(output_status || output_transferred!=416) $fatal(1,"bad result"); tick();
  for(integer i=0;i<384;i++) begin integer a;
   if(i<256) a=(i/64)*96+i%64;
   else if(i<320) a=384+((i-256)/32)*64+(i-256)%32;
   else a=512+((i-320)/32)*64+(i-320)%32;
   if(host[dest+i]!==8'(a)) $fatal(1,"raw mismatch job=%d i=%d got=%h want=%h",s,i,host[dest+i],8'(a));
  end
  for(integer i=0;i<32;i++) if(host[dest+384+i]!==8'hc0+i) $fatal(1,"encoded mismatch");
 endtask
initial begin
 integer base_fences, base_writes;
 repeat(4) tick();reset=0;run_job(0,2048,55);run_job(1,4096,56);
 if(fences!=4 || releases!=2) $fatal(1,"counts");
 // Abort after descriptor acceptance, before reader command/request acceptance.
 tick(); job_slot=0; job_destination=2048; job_valid=1; tick(); job_valid=0;
 raw_desc_slot=0; raw_desc_frame_id=70; raw_desc_valid=1; #1; wait(raw_desc_ready); tick(); raw_desc_valid=0;
 quiesce=1; base_fences=fences; wait(idle); tick();
 if(fences!=base_fences || !raw_cmd_ready || rc_pending) $fatal(1,"pre-DMA abort");
 quiesce=0; tick(); tick();
 // Abort after first posted beat; require requester fence before idle.
 job_slot=0; job_destination=2048; job_valid=1; tick(); job_valid=0;
 raw_desc_slot=0; raw_desc_frame_id=71; raw_desc_valid=1; #1; wait(raw_desc_ready); tick(); raw_desc_valid=0;
 base_fences=fences; base_writes=write_heads; wait(write_heads>base_writes); tick(); quiesce=1;
 wait(idle); tick();
 if(fences!=base_fences+1 || !raw_cmd_ready || rc_pending || has_write) $fatal(1,"partial-DMA abort fence/drain");
 quiesce=0; tick(); tick();
 // Mismatched bank descriptor must never reach AXI or PCIe.
 expect_bad=1; job_slot=1; job_destination=4096; job_valid=1; tick(); job_valid=0;
 raw_desc_slot=1; raw_desc_base=64'h2000; raw_desc_frame_id=72; raw_desc_valid=1;
 #1; wait(raw_desc_ready); base_writes=write_heads; tick(); raw_desc_valid=0;
 wait(raw_release_valid); if(raw_release_good || !fault) $fatal(1,"bank mismatch not rejected"); tick();
 if(write_heads!=base_writes || rem!=0 || rvalid) $fatal(1,"invalid bank accessed memory");
 $display("CAM5_REAL_DMA_PASS fences=%0d cycles=%0d",fences,cycles);$finish;
end
endmodule
