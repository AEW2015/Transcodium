`timescale 1ns/1ps
// Nine separate plane totals. Inputs as in family42. Supply plane=0,1,2
// and source at the destination coordinate of every emitted pixel. first
// marks the first emitting row, last the final pixel of the plane.
module score42(
 input wire clk,reset,in_valid,emit,first_row,last,
 input wire [1:0] plane,
 input wire [3:0] col,input wire [2:0] xmode,ymode,
 input wire [55:0] pixels,input wire [7:0] source,
 output wire out_valid,output wire [71:0] result,
 output reg ready,output reg [1:0] side,
 output reg [224:0] distortion
);
 family42 samples(.clk,.reset,.in_valid,.emit,.col,.xmode,.ymode,.pixels,.out_valid,.result);
 // Delay tags for the fixed 10-stage interpolation path.
 reg [15:0] tag [0:9];
 reg [2:0] valid,beginning,ending;
 reg [1:0] color[0:2];
 wire [7:0] src=tag[9][7:0];
 wire [3:0] column=tag[9][11:8];
 wire first=tag[9][12],final_pixel=tag[9][13];
 wire [1:0] channel=tag[9][15:14];
 for(genvar i=0;i<9;i=i+1)begin:lanes
    wire signed [8:0] e=$signed({1'b0,src})-$signed({1'b0,result[i*8+:8]});
    (* ram_style="distributed" *) reg signed [8:0] row[0:15];
    reg signed [8:0] left,error;
    reg signed [9:0] ddx,ddy;
    reg [15:0] square;
    reg [9:0] edges;
    reg [16:0] term;
    reg [24:0] running;
    wire [8:0] u=ddx[9]?-ddx[8:0]:ddx[8:0];
    wire [8:0] v=ddy[9]?-ddy[8:0]:ddy[8:0];
    wire [24:0] after=(beginning[2]?0:running)+25'(term);
    always @(posedge clk)begin
       if(out_valid)begin
          error<=e;
          row[column]<=e;left<=e;
          ddx<=column==0?10'sd0:e-left;
          ddy<=first?10'sd0:e-row[column];
       end
       square<=16'(error*error);
       edges<={1'b0,u}+{1'b0,v};
       term<=color[1]!=0?{square,1'b0}:{1'b0,square}+{5'd0,edges,2'd0};
       if(valid[2])begin
          running<=after;
          if(ending[2])distortion[i*25+:25]<=after;
       end
    end
 end
 always @(posedge clk)begin
    tag[0]<={plane,last,first_row,col,source};
    for(integer j=1;j<10;j=j+1)tag[j]<=tag[j-1];
    color[0]<=channel;color[1]<=color[0];color[2]<=color[1];
    valid<={valid[1:0],out_valid};
    beginning<={beginning[1:0],first&&column==0};
    ending<={ending[1:0],final_pixel};
    ready<=valid[2]&&ending[2];side<=color[2];
    if(reset)begin valid<=0;ready<=0;end
 end
endmodule
