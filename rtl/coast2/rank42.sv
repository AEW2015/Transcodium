`timescale 1ns/1ps
// Cell priority pass. Accept eight horizontal pixels per cycle in raster order
// within each 16x16, cells 0..299 raster. mv and next_mv are already in the
// motion dictionary, the latter is ignored at the right edge. Backpressure
// between selected runs. No new frame may begin before done.
module rank42(
 input logic clk,reset,valid,input logic [63:0] src,pred,
 input logic [13:0] mv,next_mv,input logic end_row,
 output wire offer,output wire [8:0] first,output wire [3:0] length,
 input logic take,output logic done
);
 logic [4:0] pos;
 logic [3:0] transfer,eoc,finish,nonzero;
 wire signed [8:0] e[0:7];
 logic signed [8:0] tail;
 wire [16:0] term[0:7];
 for(genvar i=0;i<8;i++)begin:strip
    assign e[i]=$signed({1'b0,src[i*8+:8]})-$signed({1'b0,pred[i*8+:8]});
    logic signed [8:0] above[0:1],error;
    logic signed [9:0] ddx,ddy;
    logic [15:0] square;
    logic [9:0] edges;
    wire [8:0] u=ddx[9]?-ddx[8:0]:ddx[8:0];
    wire [8:0] v=ddy[9]?-ddy[8:0]:ddy[8:0];
    wire signed [8:0] prev;
    if(i==0)assign prev=pos[0]==0?e[i]:tail;
    else assign prev=e[i-1];
    always_ff @(posedge clk)begin
       if(valid)begin
          error<=e[i];ddx<=e[i]-prev;
          ddy<=pos<2?10'sd0:e[i]-above[pos[0]];
          above[pos[0]]<=e[i];
       end
       square<=16'(error*error);
       edges<={1'b0,u}+{1'b0,v};
    end
    assign term[i]={1'b0,square}+{5'd0,edges,2'd0};
 end
 logic [17:0] a,b,c,d;
 logic [19:0] stripe;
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
    if(valid)begin pos<=pos+1'b1;tail<=e[7];end
    a<=18'(term[0])+18'(term[1]);b<=18'(term[2])+18'(term[3]);c<=18'(term[4])+18'(term[5]);d<=18'(term[6])+18'(term[7]);
    stripe<=20'(a)+20'(b)+20'(c)+20'(d);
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
 logic [8:0] index42,idx;logic [6:0] room;
 logic [2:0] live,last;
 logic [38:0] best,pair0,finalist;
 wire [38:0] item;
 assign offer=state==OFFER;
 assign length=best[3:0];
 assign first=best[12:4]+1'b1-9'(length);
 // Scan next descriptor while the current kernel is busy.
 (* ram_style="block" *) logic [28:0] ranks[0:299];
 logic [28:0] entry;
 always_ff @(posedge clk)begin
    if(save)ranks[cell_id]<=keep?{priority42,count}:29'd0;
    else if(offer&&take)ranks[best[12:4]]<=0;
    if(state==SCAN)entry<=ranks[index42];
 end
 assign item=entry[3:0]!=0&&7'(entry[3:0])<=room ?
   {1'b1,entry[28:4],idx,entry[3:0]}:39'd0;
 always_ff @(posedge clk)begin
    idx<=index42;
    live<={live[1:0],state==SCAN};last<={last[1:0],index42==299};
    pair0<=item;finalist<=pair0;
    done<=0;
    if(live[2])begin
       if(finalist[38:13]>best[38:13])best<=finalist;
       if(last[2])state<=CHECK;
    end
    case(state)
       LOAD:if(save&&cell_id==299)begin state<=SCAN;room<=120;best<=0;index42<=0;end
       SCAN:if(index42==299)state<=DRAIN;else index42<=index42+1'b1;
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
