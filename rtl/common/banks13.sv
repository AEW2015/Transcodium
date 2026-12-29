`timescale 1ns/1ps
// 320 blocks x 8 mirrored rows. Three independent 1024-deep RAM banks.
// Select the registered word after the read, holding it when re is low.
module banks13 #(parameter integer W=16)(
 input wire clk,we,re,
 input wire [11:0] ra,wa,
 input wire [W-1:0] wd,
 output wire [W-1:0] q);
 logic [1:0] page;
 wire [W-1:0] result [0:2];
 for(genvar i=0;i<3;i++)begin: bank
    (* syn_ramstyle="block_ram" *) logic [W-1:0] data[0:1023];
    logic [W-1:0] word_q;
    always_ff @(posedge clk)begin
        if(we && wa[11:10]==i) data[wa[9:0]]<=wd;
        if(re && ra[11:10]==i) word_q<=data[ra[9:0]];
    end
    assign result[i]=word_q;
 end
 always_ff @(posedge clk)if(re) page<=ra[11:10];
 assign q=page==0 ? result[0] : page==1 ? result[1] : result[2];
`ifndef SYNTHESIS
 always_ff @(posedge clk)begin
    if(we) assert(wa<2560);
    if(re) assert(ra<2560);
 end
`endif
endmodule
