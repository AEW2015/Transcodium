`timescale 1ns/1ps
// Nine native predictions in parallel, all offsets -1,0,1 half luma.
// Phase codes 0,1 = Y integer or half. 2..5 = chroma quarter phases 0..3.
// A..G cover integer anchor -3..+3. Only signed shifts and adds.
module line42 #(parameter W=14, Z=W+8)(
 input wire clk,input wire [2:0] phase,
 input wire signed [W-1:0] a,b,c,d,e,f,g,
 output reg signed [Z-1:0] lo,mid,hi
);
 function automatic signed [Z-1:0] ext(input signed [W-1:0] q);
     ext={{(Z-W){q[W-1]}},q};
 endfunction
 wire signed [Z-1:0] A=ext(a),B=ext(b),C=ext(c),D=ext(d),E=ext(e),F=ext(f),G=ext(g);
 reg [2:0] m1,m2,m3;
 reg signed [Z-1:0] cm,cp,om,op,em,ep,u,v,t,cd,de,di,ei;
 reg signed [Z-1:0] ma,pa,mb,pb,l,r,s,d2,e2;
 reg signed [Z-1:0] neg1,neg2,pos1,pos2,pos3,d3,e3;
 always @(posedge clk)begin
    // Half phase = 38*(D+E) - 7*(C+F) + B+G
    m1<=phase;
    cm<=C+D;cp<=D+E;om<=B+E;op<=C+F;em<=A+F;ep<=B+G;
    cd<=D-C;de<=E-D;
    u<=B-C;v<=F-E;t<=C-D;
    di<=D<<<6;ei<=E<<<6;
    m2<=m1;
    ma<=em+om-(om<<<3);
    pa<=ep+op-(op<<<3);
    mb<=(cm<<<5)+(cm<<<3)-(cm<<<1);
    pb<=(cp<<<5)+(cp<<<3)-(cp<<<1);
    l<=(cd<<<4)+cd+(u<<<1);
    r<=-(de<<<4)-de+(v<<<1);
    s<=(de<<<4)+de+(t<<<1);
    d2<=di;e2<=ei;
    m3<=m2;
    neg2<=ma+mb;neg1<=ma+mb+l;
    pos1<=pa+pb+r;pos2<=pa+pb;pos3<=pa+pb+s;
    d3<=d2;e3<=e2;
    case(m3)
      0:begin lo<=neg2;mid<=d3;hi<=pos2;end
      1:begin lo<=d3;mid<=pos2;hi<=e3;end
      2:begin lo<=neg1;mid<=d3;hi<=pos1;end
      3:begin lo<=d3;mid<=pos1;hi<=pos2;end
      4:begin lo<=pos1;mid<=pos2;hi<=pos3;end
      default:begin lo<=pos2;mid<=pos3;hi<=e3;end
    endcase
 end
endmodule

// One seven-byte stencil per in_valid. Raster positions i=0..N-1,
// j=-3..N+2. Supply emit=(j>=3). Bubble-safe input. Results packed
// row-major with (-1,-1) first. Output is consumed unconditionally.
module family42(
 input wire clk,reset,in_valid,emit,
 input wire [3:0] col,input wire [2:0] xmode,ymode,
 input wire [55:0] pixels,
 output reg out_valid,output reg [71:0] result
);
 wire signed [16:0] h[0:2];
 line42 #(.W(9)) row(.clk,.phase(xmode),
   .a({1'b0,pixels[7:0]}),.b({1'b0,pixels[15:8]}),.c({1'b0,pixels[23:16]}),
   .d({1'b0,pixels[31:24]}),.e({1'b0,pixels[39:32]}),.f({1'b0,pixels[47:40]}),
   .g({1'b0,pixels[55:48]}),.lo(h[0]),.mid(h[1]),.hi(h[2]));
 reg [8:0] active;
 reg [3:0] write_line;
 reg [3:0] ci[0:3];reg [2:0] mi[0:4];
 wire [41:0] stage[0:6];
 reg [41:0] taps[0:6];
 for(genvar i=0;i<6;i=i+1)begin : line_delay
    (* ram_style="distributed" *) reg [41:0] memory[0:15];
    assign stage[i]=memory[ci[3]];
    always @(posedge clk)if(write_line[3])memory[ci[3]]<=stage[i+1];
 end
 function automatic [7:0] clip(input signed [21:0] p);
    reg signed [21:0] q;
    begin q=p+22'sd512;clip=q<0?0:q>=261120?8'd255:q[17:10];end
 endfunction
 for(genvar i=0;i<3;i=i+1)begin:vertical
    wire signed [16:0] t=h[i]+17'sd2;
    assign stage[6][i*14+:14]=t[15:2];
    wire signed [21:0] y[0:2];
    line42 vertical_filter(.clk,.phase(mi[4]),.a(taps[0][i*14+:14]),.b(taps[1][i*14+:14]),
      .c(taps[2][i*14+:14]),.d(taps[3][i*14+:14]),.e(taps[4][i*14+:14]),
      .f(taps[5][i*14+:14]),.g(taps[6][i*14+:14]),.lo(y[0]),.mid(y[1]),.hi(y[2]));
    for(genvar j=0;j<3;j=j+1)begin:finish
        always @(posedge clk)result[8*(j*3+i)+:8]<=clip(y[j]);
    end
 end
 integer k;
 always @(posedge clk)begin
    ci[0]<=col;mi[0]<=ymode;
    for(k=1;k<4;k=k+1)ci[k]<=ci[k-1];
    for(k=1;k<5;k=k+1)mi[k]<=mi[k-1];
    active<={active[7:0],in_valid&&emit};
    write_line<={write_line[2:0],in_valid};
    for(k=0;k<7;k=k+1)taps[k]<=stage[k];
    out_valid<=active[8];
    if(reset)begin active<=0;write_line<=0;out_valid<=0;end
 end
endmodule
