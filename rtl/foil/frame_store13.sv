`timescale 1ns/1ps
// Each LRAM holds one 32-bit word of every 16-byte group. Source I420
// starts at address 0 (7200 groups), padded reference at 8192 (7680).
// Load only between scans. A request stalled by req_ready must be held.
// 0 = 16 source Y, 1 = 16 reference, 2 = paired source UV,
// 3 = 9 reference and 4 source. Unused response bits are zero.
module pair_store33(
 input wire direct,output wire direct_ready,
 input wire [13:0] direct_addr,output wire [127:0] direct_data,
 input wire clk,reset,
 input wire load_valid,
 output wire load_ready,
 input wire [13:0] load_addr,
 input wire [127:0] load_data,
 input wire req_valid,
 output wire req_ready,
 input wire [1:0] req_kind,req_plane,
 input wire signed [9:0] req_x,req_y,src_x,src_y,
 input wire src_visible,
 output logic rsp_valid,
 input wire rsp_ready,
 output logic [167:0] rsp_data
);
 logic vin,vrow,v0,v1,vram;
 wire advance=!rsp_valid||rsp_ready;
 assign load_ready=!reset&&!vin&&!vrow&&!v0&&!v1&&!vram&&!rsp_valid;
 // Adjacent writes are accepted on successive edges. A read
 // accepted immediately behind a write reaches RAM one edge later.
 logic write;
 logic [13:0] staged_addr;
 logic [127:0] staged_data;
 always_ff @(posedge clk)begin
    write<=load_ready&&load_valid;
    staged_addr<=load_addr;
    staged_data<=load_data;
 end
`ifndef SYNTHESIS
 always_ff @(posedge clk)if(!reset)assert(!write||!v0);
`endif
 assign req_ready=!reset&&advance&&!load_valid;
 wire fire=req_ready&&req_valid;

 wire uv=req_plane!=0;
 wire [8:0] xmax=uv?159:319;
 wire [7:0] ymax=uv?127:255;
 wire [8:0] x=req_x[9]?0:req_x[8:0]>xmax?xmax:req_x[8:0];
 wire [7:0] y=req_y[9]?0:req_y[8:0]>{1'b0,ymax}?ymax:req_y[7:0];
 function automatic logic [13:0] word_addr(input logic isref,input logic [1:0] p,
     input logic [8:0] col,input logic [7:0] row);
    logic [13:0] offset,line;
    begin
      offset=isref?(p==0?8192:p==1?13312:14592):(p==0?0:p==1?4800:6000);
      line=(14'(row)<<3)+(14'(row)<<1);
      word_addr=offset+(p==0?line<<1:line)+14'(col[8:4]);
    end
 endfunction
 logic [8:0] col0,col;
 logic [7:0] row0;
 logic [1:0] plane0,cmd0,cmd;
 logic [4:0] edge0,edge_q;
 logic [8:0] sx0;
 logic [7:0] sy0;
 logic [1:0] sel;
 logic vis,vis0,tail0,last_group;
 logic [13:0] line_q,src_addr;
 always_ff @(posedge clk)if(advance)begin
    col0<=x;row0<=y;plane0<=req_plane;cmd0<=req_kind;
    sx0<=src_x[8:0];sy0<=src_y[7:0];vis0<=src_visible;
    edge0<=!req_x[9]?0:req_x<=-10'sd16 ?16:5'(-req_x);
    tail0<=x[8:4]==xmax[8:4];
    line_q<=word_addr(cmd0[0],plane0,9'd0,row0);
    src_addr<=word_addr(1'b0,plane0,sx0,sy0);
    last_group<=tail0;col<=col0;edge_q<=edge0;cmd<=cmd0;
    sel<=sx0[3:2];vis<=vis0;
 end
 wire [13:0] addr=line_q+14'(col[8:4]);
 wire [13:0] adjacent=addr+14'(!last_group);
 logic [13:0] aa[0:3],ab;
 logic [1:0] kind0,kind1,sel0,sel1;
 logic [3:0] offset0,offset1;
 logic [4:0] left0,left1,remain0,remain1;
 logic visible0,visible1;
 always_ff @(posedge clk) begin
    if(reset)begin vin<=0;vrow<=0;v0<=0;v1<=0;vram<=0;rsp_valid<=0;end
    else if(advance)begin
      vin<=fire;vrow<=vin;v0<=vrow;v1<=v0;vram<=v1;rsp_valid<=vram;
      kind0<=cmd;kind1<=kind0;
      offset0<=col[3:0];offset1<=offset0;
      sel0<=sel;sel1<=sel0;
      visible0<=vis;visible1<=visible0;
      left0<=edge_q;left1<=left0;
      remain0<=last_group?5'd16-{1'b0,col[3:0]}:5'd16;remain1<=remain0;
      ab<=cmd==2?addr+14'd1200:cmd==3?src_addr:adjacent;
      for(int i=0;i<4;i++)
        aa[i]<=cmd==3 && col[3:2]>2'(i)?adjacent:addr;
    end
 end
 wire [127:0] a,b;
 // v0 occupies the RAM issue stage. v1 may hold a returned word while
 // the response pipeline is stalled. Source-only kind zero ignores B.
 assign direct_ready=!reset&&!write&&!load_valid&&(!v0||kind0==0)&&
                     (advance||!v1||kind1==0);
 wire bypass=direct&&direct_ready;
 wire [13:0] addr_b=bypass?direct_addr:ab;
 assign direct_data=b;
 for(genvar g=0;g<4;g++)begin:banks
   wire [13:0] wa=write?staged_addr:aa[g];
   wire ena=write||(v0&&advance);
   wire enb=bypass||(v0&&advance);
`ifdef PRIMITIVE13
   DPSC512K #(.OUTREG_A("NO_REG"),.OUTREG_B("NO_REG"),.GSR("DISABLED"),.ECC_BYTE_SEL("BYTE_EN")) ram (
    .CLK(clk),.CEOUTA(1'b1),.CEOUTB(1'b1),.CEA(ena),.CSA(1'b1),.WEA(write),.ADA(wa),.BENA_N(4'b0),.RSTA(1'b0),
    .DIA(staged_data[g*32+:32]),.DOA(a[g*32+:32]),
    .CEB(enb),.CSB(1'b1),.WEB(1'b0),.ADB(addr_b),.BENB_N(4'b0),.RSTB(1'b0),
    .DIB(32'b0),.DOB(b[g*32+:32]));
`else
   (* ram_style="huge", lram *) logic [31:0] mem[0:16383];
   logic [31:0] qa,qb;
   always_ff @(posedge clk)begin
      if(ena)begin
          if(write)mem[wa]<=staged_data[g*32+:32];
          else qa<=mem[wa];
      end
      if(enb)qb<=mem[addr_b];
   end
   assign a[g*32+:32]=qa;
   assign b[g*32+:32]=qb;
`endif
 end
 logic [127:0] a2,b2;
 logic [1:0] kind2,sel2;
 logic [3:0] offset2;
 logic [4:0] left2,remain2;
 logic visible2;
 always_ff @(posedge clk)if(advance)begin
    a2<=a;b2<=b;kind2<=kind1;sel2<=sel1;offset2<=offset1;
    left2<=left1;remain2<=remain1;visible2<=visible1;
 end
 // A nine-byte strip spans at most three 32-bit words. Read wrapped
 // words in the low banks from the next group and reserve B for source.
 wire [255:0] pair={kind2==3?a2:b2,a2};
 wire [127:0] aligned=128'(pair>>{offset2,3'b0});
 wire [255:0] border={aligned,{16{a2[7:0]}}};
 wire [127:0] left_aligned=128'(border>>{5'd16-left2,3'b0});
 wire [127:0] patch_data;
 for(genvar j=0;j<16;j++)begin:edge_pixels
   assign patch_data[j*8+:8]=remain2<=j?a2[127:120]:left_aligned[j*8+:8];
 end
 wire [63:0] source_pair=visible2?b2[{sel2[1],6'd0}+:64]:0;
 always_ff @(posedge clk)if(advance)begin
    case(kind2)
      0:rsp_data<={40'd0,a2};
      1:rsp_data<={40'd0,patch_data};
      2:rsp_data<={40'd0,offset2[3]?{b2[127:64],a2[127:64]}:{b2[63:0],a2[63:0]}};
      3:rsp_data<={source_pair,patch_data[103:0]};
    endcase
 end
endmodule
