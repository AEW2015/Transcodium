`timescale 1ns/1ps
module i420_source_dma_reader_tb;
reg clk=0,reset=1,cmd_valid=0,abort=0,arready=1,rvalid=0,rlast=0,out_ready=0,status_ready=0;
reg [63:0] cmd_base=64'h1000,cmd_id=0; reg [255:0] rdata=0; reg [1:0] rresp=0;
wire cmd_ready,arvalid,rready,out_valid,out_last,status_valid,status_good,cancel_valid;
reg cancel_ack=0; reg inject_error=0;
wire [63:0] araddr,out_id,status_id; wire [7:0] arlen; wire [255:0] out_data; wire [31:0] out_keep;
i420_source_dma_reader dut(.arsize(), .arburst(), .*);
always #5 clk=~clk;
integer cycles=0,beats_left=0,bytes=0,burst_count=0,j,src_addr,idx,plane_i,row_i,col_i;
reg [63:0] read_addr=0; reg stalled=0; reg [255:0] old_data; reg old_last; reg [63:0] old_id;
reg [7:0] pattern;
function [7:0] mem(input [63:0] addr);
 begin mem=(addr ^ (addr>>8) ^ (addr>>16) ^ (addr>>24)) & 255; end
endfunction
always @(posedge clk) begin
 cycles<=cycles+1;
 if(cycles>1000000) $fatal(1,"timeout");
 if(arvalid && arready) begin
  if(beats_left!=0 || rvalid) $fatal(1,"overlapping burst");
  if(arlen>15 || araddr[4:0]!=0 || araddr[11:0]+(arlen+1)*32>4096) $fatal(1,"invalid AR burst");
  beats_left<=arlen+1; read_addr<=araddr; burst_count<=burst_count+1;
 end
 if(!rvalid && beats_left!=0 && cycles%7!=0) begin
  for(integer k=0;k<32;k=k+1) rdata[k*8+:8]<=mem(read_addr+k);
  rlast<=beats_left==1; rresp<=inject_error ? 2'b10 : 2'b00; rvalid<=1;
 end
 if(rvalid && rready) begin rvalid<=0; beats_left<=beats_left-1; read_addr<=read_addr+32; end
 if(stalled && (!out_valid || out_data!==old_data || out_last!==old_last || out_id!==old_id)) $fatal(1,"stalled output changed");
 stalled<=out_valid && !out_ready && !(cancel_valid && cancel_ack);
 if(out_valid && !out_ready) begin old_data<=out_data; old_last<=out_last; old_id<=out_id; end
 if(out_valid && out_ready && out_id==1) begin
  if(out_keep!==32'hffffffff) $fatal(1,"keep");
  if(out_last !== (bytes+32==3133440)) $fatal(1,"last at %0d",bytes);
  for(integer k=0;k<32;k=k+1) begin
   idx=bytes+k;
   if(idx<2088960) begin plane_i=0; row_i=idx/1920; col_i=idx%1920; src_addr=4096+row_i*2048+col_i; end
   else if(idx<2611200) begin plane_i=1; idx=idx-2088960; row_i=idx/960; col_i=idx%960; src_addr=4096+2228224+row_i*1024+col_i; end
   else begin plane_i=2; idx=idx-2611200; row_i=idx/960; col_i=idx%960; src_addr=4096+2785280+row_i*1024+col_i; end
   if(out_data[k*8+:8]!==mem(src_addr)) $fatal(1,"data byte %0d",bytes+k);
  end
  bytes=bytes+32;
 end
end
always @(negedge clk) if(!reset) out_ready<=cycles%11>=3;
task command(input [63:0] base,input [63:0] id); begin
 wait(cmd_ready); @(negedge clk); cmd_base=base; cmd_id=id; cmd_valid=1;
 do @(posedge clk); while(!cmd_ready); @(negedge clk); cmd_valid=0;
end endtask
task status(input [63:0] id,input integer good); begin
 wait(status_valid); if(status_id!==id || status_good!==good) $fatal(1,"status id=%0d good=%0d",status_id,status_good);
 @(negedge clk); status_ready=1; @(negedge clk); status_ready=0;
end endtask
initial begin
 repeat(4) @(negedge clk); reset=0;
 command(4096,1); status(1,1);
 if(bytes!=3133440) $fatal(1,"length %0d",bytes);
 $display("FULL_PASS bytes=%0d bursts=%0d cycles=%0d",bytes,burst_count,cycles);
 command(4097,2); status(2,0);
 command(4096,3);
 wait(rvalid && rready && !rlast); @(negedge clk); abort=1; @(negedge clk); abort=0;
 status(3,0); if(beats_left!=0 || rvalid) $fatal(1,"failed to drain");
 command(4096,4);
 wait(out_valid); force out_ready=0; @(negedge clk); abort=1; @(negedge clk); abort=0;
 repeat(4) @(negedge clk); if(!cancel_valid) $fatal(1,"missing cancel request");
 cancel_ack=1; @(negedge clk); cancel_ack=0; release out_ready;
 status(4,0);
 command(4096,5); inject_error=1; status(5,0); inject_error=0;
 force arready=0; command(4096,6); wait(arvalid); @(negedge clk); abort=1;
 @(negedge clk); abort=0; repeat(3) @(negedge clk);
 if(!arvalid) $fatal(1,"ARVALID withdrawn before handshake");
 release arready; arready=1; status(6,0);
 $display("ABORT_PASS cycles=%0d",cycles); $finish;
end
endmodule
