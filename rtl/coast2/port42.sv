`timescale 1ns/1ps
// Test harness for the actual Foil pair_store33 and mirrored prediction
// rows. load/put preload the arrays already resident after compensation.
// Issue one request per four accepted samples, using the packed response
// to deliver a seven-byte stencil and its corresponding current sample.
module port42(
 input wire clk,reset,start,rank,
 input wire ready,take,input wire [167:0] data,
 output wire send,dump,output wire [1:0] kind,output reg [1:0] channel,
 output wire signed [9:0] req_x,req_y,src_x,src_y,
 output wire [11:0] read_addr,input wire [255:0] dump_y,
 input wire [4:0] xcell,ycell,input wire [3:0] length,
 input wire [13:0] center,
 output wire valid,done,
 output wire [63:0] four_src,four_pred,
 output wire [7:0] source,output wire [55:0] pixels,
 output wire [1:0] plane,output wire [3:0] col,
 output wire first_row,emit,last,output wire [2:0] xmode,ymode
);
 reg [4:0] bx,by,row;
 reg [3:0] x,remaining;
 reg [1:0] hold;
 reg running;
 wire uv=channel!=0;
 wire [8:0] xx=uv?{1'b0,bx,3'b0}:{bx,4'b0};
 wire [8:0] yy=uv?{1'b0,by,3'b0}:{by,4'b0};
 wire [8:0] sx=xx+9'(x);
 wire [4:0] source_row=rank?row:row<6?5'd0:row-5'd6;
 wire [8:0] sy=yy+9'(source_row);
 wire signed [9:0] dx=10'($signed(center[6:0]));
 wire signed [9:0] dy=10'($signed(center[13:7]));
 wire signed [9:0] rx=$signed({1'b0,sx})+(dx>>>(uv?2:1))-10'sd3;
 wire signed [9:0] ry=$signed({1'b0,yy})+(dy>>>(uv?2:1))+$signed({5'd0,row})-10'sd3;
 assign send=running&&hold==0;
 wire tail=rank||x==(uv?4:12);
 wire bottom=row==(rank?15:uv?13:21);
 wire end_frame=tail&&bottom&&(rank?(bx==19&&by==14):(channel==2&&remaining==1));
 wire request=send&&ready;
 assign kind=rank?2'd0:2'd3;
 assign req_x=rank?$signed({1'b0,sx}):rx;
 assign req_y=rank?$signed({1'b0,sy}):ry;
 assign src_x=$signed({1'b0,sx});
 assign src_y=$signed({1'b0,sy});
 // No response stalls. Six cycles of fixed-latency tags.
 wire [4:0] sb=5'(by[4:2])*5'd5+5'(bx[4:2]);
 wire [11:0] ra={sb,by[1],bx[1],by[0],bx[0],row[2:0]^{3{row[3]}}};
 reg [23:0] tags[0:5];
 assign read_addr=tags[5][23:12];
 wire [1:0] p=tags[5][11:10];
 wire [4:0] y=tags[5][9:5];
 wire [3:0] sxq=tags[5][4:1];
 wire final_word=tags[5][0];
 reg [3:0] group_x;
 reg [4:0] group_y;
 reg [1:0] group_plane;
 reg [2:0] amount;
 reg [127:0] response;
 reg [31:0] current;
 reg final_group;
 wire [127:0] prediction;
 assign dump=take&&rank;
 for(genvar g=0;g<16;g++)begin:columns
    wire [15:0] pixel=dump_y[16*g+:16];
    assign prediction[8*g+:8]=group_y[3]?pixel[15:8]:pixel[7:0];
 end
 wire [1:0] lane=2'd0-amount[1:0];
 assign four_src=response[63:0];
 assign four_pred=prediction[{amount[0],6'b0}+:64];
 assign pixels=response[55:0];
 assign source=current[7:0];
 assign plane=group_plane;
 assign col=group_x+4'(lane);
 assign emit=group_y>=6;
 assign first_row=group_y==6;
 assign last=group_y==(group_plane==0?21:13)&&col==(group_plane==0?15:7);
 assign valid=amount!=0;
 assign done=amount==1&&final_group;
 assign xmode=group_plane==0?{2'b0,center[0]}:3'd2+3'(center[1:0]);
 assign ymode=group_plane==0?{2'b0,center[7]}:3'd2+3'(center[8:7]);
 always @(posedge clk)begin
    tags[0]<={ra,channel,row,x,end_frame};
    for(integer k=1;k<6;k=k+1)tags[k]<=tags[k-1];
    if(start)begin
       running<=1;bx<=rank?0:xcell;by<=rank?0:ycell;remaining<=length;
       x<=0;row<=0;channel<=0;hold<=0;
    end else if(request)begin
       hold<=rank?1:3;
       if(end_frame)running<=0;
       else if(!tail)x<=x+4;
       else begin
          x<=0;
          if(!bottom)row<=row+1'b1;
          else begin
             row<=0;
             if(rank)begin
                if(bx==19)begin bx<=0;by<=by+1'b1;end else bx<=bx+1'b1;
             end else if(channel!=2)channel<=channel+1'b1;
             else begin channel<=0;bx<=bx+1'b1;remaining<=remaining-1'b1;end
          end
       end
    end else if(hold!=0)hold<=hold-1'b1;
    if(take)begin
       amount<=rank?2:4;
       response<=data[127:0];
       current<=sxq[2]?data[167:136]:data[135:104];
       group_y<=y;group_x<=sxq;group_plane<=p;final_group<=final_word;
    end else if(valid)begin
       amount<=amount-1'b1;response<=rank?response>>64:response>>8;current<=current>>8;
    end
    if(reset)begin amount<=0;running<=0;hold<=0;end
    else if(take)assert(amount<=1);
 end
endmodule
