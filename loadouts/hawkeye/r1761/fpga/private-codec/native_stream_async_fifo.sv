`timescale 1ns/1ps
// Fall-through dual-clock FIFO. The wrapper supplies coordinated assertion and
// domain-synchronous reset release; independently resetting one side is invalid.
module p4v2_native_stream_async_fifo #(
 parameter int WIDTH=44, DEPTH=16, ADDR_W=$clog2(DEPTH),
 parameter bit PREDECODE_WRITE_GRAY=1'b0
)(
 input logic w_clk,w_reset_n,w_valid,
 output wire w_ready,
 input logic [WIDTH-1:0] w_data,
 output wire [ADDR_W:0] w_credits,
 // Exact same-cycle local empty/fully-returned predicate; numeric credits remain.
 output wire w_all_returned,
 input logic r_clk,r_reset_n,
 output wire r_valid,
 input logic r_ready,
 output wire [WIDTH-1:0] r_data,
 output wire [ADDR_W:0] r_available
);
 (* ramstyle="M20K" *) logic [WIDTH-1:0] memory[DEPTH];
 logic [ADDR_W:0] w_binary,r_binary;
 // The memory read address deliberately has no asynchronous reset. Data is
 // unobservable while r_valid=0; the first receiving edge after reset aligns
 // this address with the reset pointer well before any pointer can publish.
 // Do not preserve this register: it should absorb into the M20K read address.
 logic [ADDR_W-1:0] r_read_address;
 // R8 physical-source protection: Gray must leave a preserved source FF,
 // never a retimed/distributed combinational binary-to-Gray XOR network.
 (* preserve,dont_merge,dont_retime *) logic [ADDR_W:0] w_gray,r_gray;
 logic full,empty;
 (* ASYNC_REG="TRUE",preserve,dont_merge,dont_retime *) logic [ADDR_W:0] rgray_w1,rgray_w2,rgray_w3;
 (* ASYNC_REG="TRUE",preserve,dont_merge,dont_retime *) logic [ADDR_W:0] wgray_r1,wgray_r2,wgray_r3;
 // This local enable is only consumed inside the asynchronous-reset
 // priority branch. External ready still deasserts immediately on reset.
 wire push_slot = PREDECODE_WRITE_GRAY ? !full : w_ready;
 wire push = w_valid && push_slot;
 wire [ADDR_W:0] w_next=w_binary+(ADDR_W+1)'(push);
 wire [ADDR_W:0] r_next=r_binary+(ADDR_W+1)'(r_valid&&r_ready);
 wire [ADDR_W:0] r_gray_next=(r_next>>1)^r_next;
 localparam logic [ADDR_W:0] FULL_MASK={2'b11,{(ADDR_W-1){1'b0}}};
 // Shannon predecode: the late accepted push/pop selects already-computed
 // next-flag choices. No flag/credit/ready pipeline or cycle is added.
 wire [ADDR_W:0] w_plus=w_binary+(ADDR_W+1)'(1);
 wire [ADDR_W:0] r_plus=r_binary+(ADDR_W+1)'(1);
 wire [ADDR_W:0] w_gray_hold=(w_binary>>1)^w_binary;
 wire [ADDR_W:0] r_gray_hold=(r_binary>>1)^r_binary;
 wire [ADDR_W:0] w_gray_advance=(w_plus>>1)^w_plus;
 // For the decoder response channels, choose an already encoded pointer after the late ready
 // decision. The preserved register still publishes on the original edge.
 wire [ADDR_W:0] w_gray_next=PREDECODE_WRITE_GRAY ?
        (push ? w_gray_advance : w_gray_hold) : ((w_next>>1)^w_next);
 wire [ADDR_W:0] r_gray_advance=(r_plus>>1)^r_plus;
 wire full_if_hold=w_gray_hold==(rgray_w3^FULL_MASK);
 wire full_if_advance=w_gray_advance==(rgray_w3^FULL_MASK);
 wire empty_if_hold=r_gray_hold==wgray_r3;
 wire empty_if_advance=r_gray_advance==wgray_r3;
 function automatic logic [ADDR_W:0] binary(input logic [ADDR_W:0] gray);
  logic [ADDR_W:0] result;
  result[ADDR_W]=gray[ADDR_W];
  for(int i=ADDR_W-1;i>=0;i--)result[i]=result[i+1]^gray[i];
  return result;
 endfunction
 assign w_ready=w_reset_n&&!full;
 assign r_valid=r_reset_n&&!empty;
 // A stalled W transfer holds a private copy of the current head.
 // RAM may look one slot ahead whenever a word is live. This removes
 // downstream fault, grant and ready from all wide RAM address inputs.
 // The prefetched slot can be consumed only after synchronized ownership
 // and the original pop, even on a transition to or from empty.
 wire [WIDTH-1:0] from_ram=memory[r_read_address];
 if (WIDTH==288 && DEPTH==8) begin : write_lookahead
  logic blocked;
  logic [WIDTH-1:0] saved;
  always_ff @(posedge r_clk or negedge r_reset_n)
   if(!r_reset_n) blocked<=0;
   else blocked<=!empty && !r_ready;
  always_ff @(posedge r_clk) begin
   r_read_address<=empty ? r_binary[ADDR_W-1:0] : r_plus[ADDR_W-1:0];
   if(!blocked) saved<=from_ram;
  end
  assign r_data=blocked ? saved : from_ram;
 end else begin : ordinary_head
  always_ff @(posedge r_clk) r_read_address<=r_next[ADDR_W-1:0];
  assign r_data=from_ram;
 end
 assign w_credits=(ADDR_W+1)'(DEPTH)-(w_binary-binary(rgray_w3));
 assign w_all_returned=(w_gray==rgray_w3);
 assign r_available=binary(wgray_r3)-r_binary;
 initial begin assert(DEPTH>=2&&(DEPTH&(DEPTH-1))==0); assert((1<<ADDR_W)==DEPTH); end
 always_ff @(posedge w_clk or negedge w_reset_n)begin
  if(!w_reset_n)begin w_binary<=0;w_gray<=0;full<=0;rgray_w1<=0;rgray_w2<=0;rgray_w3<=0;end
  else begin
   rgray_w1<=r_gray;rgray_w2<=rgray_w1;rgray_w3<=rgray_w2;
   w_binary<=PREDECODE_WRITE_GRAY ? (push ? w_plus : w_binary) : w_next;
   w_gray<=w_gray_next;
   full<=push?full_if_advance:full_if_hold;
   // The current write slot is unowned while !full. Pre-fill its payload
   // independently of late producer-valid/fault logic; only actual acceptance
   // publishes it through the unchanged binary/Gray pointer updates above.
   // Never write when full: that slot is still reader-owned across wrap.
   if(push_slot)memory[w_binary[ADDR_W-1:0]]<=w_data;
  end
 end
 always_ff @(posedge r_clk or negedge r_reset_n)begin
  if(!r_reset_n)begin r_binary<=0;r_gray<=0;empty<=1;wgray_r1<=0;wgray_r2<=0;wgray_r3<=0;end
  else begin
   wgray_r1<=w_gray;wgray_r2<=wgray_r1;wgray_r3<=wgray_r2;
   r_binary<=r_next;r_gray<=r_gray_next;
   empty<=(r_valid&&r_ready)?empty_if_advance:empty_if_hold;
  end
 end
endmodule
