`timescale 1ns/1ps
// Cell priority pass. Accept four horizontal pixels per cycle in raster order
// within each 16x16, cells 0..299 raster. mv and next_mv are already in the
// motion dictionary, the latter is ignored at the right edge. Backpressure
// between selected runs. No new frame may begin before done.
module rank42(
 input logic clk,reset,valid,input logic [31:0] src,pred,
 input logic [13:0] mv,next_mv,input logic end_row,
 output wire offer,output wire [8:0] first,output wire [3:0] length,
 input logic take,output logic done
);
 logic [5:0] pos;
 logic [3:0] transfer,eoc,finish,nonzero;
 wire signed [8:0] e[0:3];
 logic signed [8:0] tail;
 wire [16:0] term[0:3];
 for(genvar i=0;i<4;i++)begin:strip
    assign e[i]=$signed({1'b0,src[i*8+:8]})-$signed({1'b0,pred[i*8+:8]});
    logic signed [8:0] above[0:3],error;
    logic signed [9:0] ddx,ddy;
    logic [15:0] square;
    logic [9:0] edges;
    wire [8:0] u=ddx[9]?-ddx[8:0]:ddx[8:0];
    wire [8:0] v=ddy[9]?-ddy[8:0]:ddy[8:0];
    wire signed [8:0] prev;
    if(i==0)assign prev=pos[1:0]==0?e[i]:tail;
    else assign prev=e[i-1];
    always_ff @(posedge clk)begin
       if(valid)begin
          error<=e[i];ddx<=e[i]-prev;
          ddy<=pos<4?10'sd0:e[i]-above[pos[1:0]];
          above[pos[1:0]]<=e[i];
       end
       square<=16'(error*error);
       edges<={1'b0,u}+{1'b0,v};
    end
    assign term[i]={1'b0,square}+{5'd0,edges,2'd0};
 end
 logic [17:0] a,b;
 logic [18:0] stripe;
 logic [28:0] sum;
 logic [3:0] count;
 wire [28:0] total=sum+29'(stripe);
 wire [3:0] offset=count<2?1:count<4?2:count<8?3:4;
 wire [24:0] priority42=25'(total>>offset);
 logic [8:0] cell_id;
 wire save=transfer[3]&&eoc[3];
 wire keep=nonzero[3]&&finish[3]&&count<=8;
 always_ff @(posedge clk)begin
    transfer<={transfer[2:0],valid};eoc<={eoc[2:0],&pos};
    finish<={finish[2:0],end_row||mv!=next_mv};
    nonzero<={nonzero[2:0],mv!=0};
    if(valid)begin pos<=pos+1'b1;tail<=e[3];end
    a<=18'(term[0])+18'(term[1]);b<=18'(term[2])+18'(term[3]);stripe<=19'(a)+19'(b);
    if(transfer[3])begin
       sum<=total;
       if(eoc[3])begin
           cell_id<=cell_id==299?0:cell_id+1'b1;
           if(finish[3])begin count<=1;sum<=0;end
           else if(count<9)count<=count+1'b1;
       end
    end
    if(reset)begin pos<=0;transfer<=0;cell_id<=0;count<=1;sum<=0;end
 end
 typedef enum logic [2:0] {LOAD,SCAN,DRAIN,CHECK,OFFER} state_t;
 state_t state;
 logic [6:0] index42,idx,room;
 logic [2:0] live,last;
 logic [38:0] best,pair0,pair1,finalist;
 wire [38:0] item[0:3];
 assign offer=state==OFFER;
 assign length=best[3:0];
 assign first=best[12:4]+1'b1-9'(length);
 for(genvar g=0;g<4;g++)begin:bank
    (* ram_style="block" *) logic [28:0] ranks[0:74];
    logic [28:0] entry;
    always_ff @(posedge clk)begin
       if(save&&cell_id[1:0]==2'(g))ranks[cell_id[8:2]]<=keep?{priority42,count}:29'd0;
       else if(offer&&take&&best[5:4]==2'(g))ranks[best[12:6]]<=0;
       if(state==SCAN)entry<=ranks[index42];
    end
    assign item[g]=entry[3:0]!=0&&7'(entry[3:0])<=room ?
        {1'b1,entry[28:4],idx,2'(g),entry[3:0]}:39'd0;
 end
 // Read the true 25-bit priority with a low-cost invalid guard. 16x16
 // worst case (255^2+4*2*510)*256 < 2^25; for length 1,2,3,4..7,8
 // the shift is 1,2,2,3,4. Carry the 25th bit explicitly below.
 always_ff @(posedge clk)begin
    idx<=index42;
    live<={live[1:0],state==SCAN};last<={last[1:0],index42==74};
    pair0<=item[0][38:13]>=item[1][38:13]?item[0]:item[1];
    pair1<=item[2][38:13]>=item[3][38:13]?item[2]:item[3];
    finalist<=pair0[38:13]>=pair1[38:13]?pair0:pair1;
    done<=0;
    if(live[2])begin
       if(finalist[38:13]>best[38:13])best<=finalist;
       if(last[2])state<=CHECK;
    end
    case(state)
       LOAD:if(save&&cell_id==299)begin state<=SCAN;room<=120;best<=0;index42<=0;end
       SCAN:if(index42==74)state<=DRAIN;else index42<=index42+1'b1;
       CHECK:if(length==0)begin state<=LOAD;done<=1;end else state<=OFFER;
       OFFER:if(take)begin
          room<=room-7'(length);index42<=0;best<=0;
          if(room==7'(length))begin done<=1;state<=LOAD;end
          else state<=SCAN;
       end
       default:;
    endcase
    if(reset)begin live<=0;state<=LOAD;done<=0;end
 end
endmodule
