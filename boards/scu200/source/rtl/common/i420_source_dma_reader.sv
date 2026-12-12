`timescale 1ns/1ps
// Read padded planar source from strided memory, emit packed I420 in order.
module i420_source_dma_reader #(
 parameter integer WIDTH=1920, HEIGHT=1088, Y_PITCH=2048, C_PITCH=1024,
 parameter integer MAX_BURST=16
)(
 (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 clk CLK",
    X_INTERFACE_PARAMETER = "XIL_INTERFACENAME clk, ASSOCIATED_BUSIF M_AXI, ASSOCIATED_RESET reset, FREQ_HZ 125000000" *)
 input wire clk,
 (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 reset RST",
    X_INTERFACE_PARAMETER = "XIL_INTERFACENAME reset, POLARITY ACTIVE_HIGH" *)
 input wire reset,
 input wire cmd_valid, output wire cmd_ready, input wire [63:0] cmd_base, cmd_id,
 input wire abort,
 output wire cancel_valid, input wire cancel_ack,
 (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARVALID" *)
 output wire arvalid,
 (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARREADY" *)
 input wire arready,
 (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARADDR",
    X_INTERFACE_PARAMETER = "XIL_INTERFACENAME M_AXI, PROTOCOL AXI4, READ_WRITE_MODE READ_ONLY, ADDR_WIDTH 64, DATA_WIDTH 256, NUM_READ_OUTSTANDING 1, MAX_BURST_LENGTH 16" *)
 output wire [63:0] araddr,
 (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARLEN" *)
 output wire [7:0] arlen,
 (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARSIZE" *)
 output wire [2:0] arsize,
 (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARBURST" *)
 output wire [1:0] arburst,
 (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RVALID" *)
 input wire rvalid,
 (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RREADY" *)
 output wire rready,
 (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RDATA" *)
 input wire [255:0] rdata,
 (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RLAST" *)
 input wire rlast,
 (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RRESP" *)
 input wire [1:0] rresp,
 output wire out_valid, input wire out_ready, output wire [255:0] out_data,
 output wire [31:0] out_keep, output wire out_last, output wire [63:0] out_id,
 output reg status_valid, input wire status_ready, output reg status_good, output reg [63:0] status_id
);
 localparam integer U_OFFSET=Y_PITCH*HEIGHT, V_OFFSET=U_OFFSET+C_PITCH*(HEIGHT/2);
 localparam [2:0] IDLE=0, REQUEST=1, RECEIVE=2, EMIT=3, FINISH=4;
 reg [2:0] state;
 reg [63:0] base,id;
 reg [1:0] plane;
 reg [31:0] row,col;
 reg [5:0] count,received,emitted;
 reg [255:0] data_fifo[0:15];
 reg failed, stop;
 wire [31:0] row_bytes=(plane==0)?WIDTH:WIDTH/2;
 wire [31:0] rows=(plane==0)?HEIGHT:HEIGHT/2;
 wire [31:0] row_left=(row_bytes-col)>>5;
 wire [12:0] boundary_bytes=13'd4096-{1'b0,araddr[11:0]};
 wire [7:0] boundary_beats=boundary_bytes>>5;
 wire [31:0] available=(row_left<MAX_BURST)?row_left:MAX_BURST;
 wire [5:0] next_count=(available<boundary_beats)?available:boundary_beats;
 wire final_burst=(plane==2 && row==rows-1 && col+count*32==row_bytes);
 assign arsize=3'd5;
 assign arburst=2'b01;
 assign cmd_ready=state==IDLE && !status_valid;
 assign araddr=base + ((plane==0)? row*Y_PITCH : ((plane==1)?U_OFFSET:V_OFFSET)+row*C_PITCH) + col;
 assign arlen=next_count-1'b1;
 assign arvalid=state==REQUEST;
 assign rready=state==RECEIVE;
 assign out_valid=state==EMIT && emitted<count;
 assign cancel_valid=state==EMIT && (stop || abort);
 assign out_data=data_fifo[emitted[3:0]];
 assign out_keep=32'hffffffff;
 assign out_last=final_burst && emitted+1==count;
 assign out_id=id;
 initial if(WIDTH<64 || WIDTH%64 || HEIGHT<2 || HEIGHT%2 || Y_PITCH<WIDTH || C_PITCH<WIDTH/2 ||
            Y_PITCH%32 || C_PITCH%32 || MAX_BURST<1 || MAX_BURST>16)
   $fatal(1,"invalid geometry or burst size");
 always @(posedge clk) begin
  if(reset) begin state<=IDLE; status_valid<=0; status_good<=0; failed<=0; stop<=0; end
  else begin
   if(status_valid && status_ready) status_valid<=0;
   if(abort && state!=IDLE && state!=FINISH) begin stop<=1; failed<=1; end
   case(state)
    IDLE: if(cmd_valid && cmd_ready) begin
      base<=cmd_base; id<=cmd_id; plane<=0; row<=0; col<=0; failed<=0; stop<=0;
      if(cmd_base[4:0]!=0) begin failed<=1; state<=FINISH; end
      else state<=REQUEST;
    end
    // Once asserted, ARVALID remains asserted even if abort arrives.
    REQUEST: if(arready) begin count<=next_count; received<=0; state<=RECEIVE; end
    RECEIVE: if(rvalid) begin
      if(received<16) data_fifo[received]<=rdata;
      received<=received+1'b1;
      if(rresp!=0 || (rlast != (received+1'b1==count))) failed<=1;
      if(rlast) begin
        if(stop || abort || failed || rresp!=0 || received+1'b1!=count) state<=FINISH;
        else begin emitted<=0; state<=EMIT; end
      end
    end
    EMIT: if((stop || abort) && cancel_ack) state<=FINISH;
    else if(out_ready) begin
      if(stop || abort) state<=FINISH;
      else if(emitted+1'b1==count) begin
        if(final_burst) state<=FINISH;
        else begin
          if(col+count*32 != row_bytes) col<=col+count*32;
          else begin col<=0; if(row+1!=rows) row<=row+1; else begin row<=0; plane<=plane+1; end end
          state<=REQUEST;
        end
      end else emitted<=emitted+1'b1;
    end
    FINISH: begin status_id<=id; status_good<=!failed && !stop && !abort; status_valid<=1; state<=IDLE; end
    default: state<=IDLE;
   endcase
  end
 end
endmodule
