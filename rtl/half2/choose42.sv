`timescale 1ns/1ps
// Exact half2 decision on runs of up to 8 held 16x16 vectors.
// Accept packed plane sums from score42 (rows of 3, offset -1,-1 first).
// clear precedes the first plane, start follows the last. Hold neighbor
// fields constant until done. Luma ranks before the two chroma finalists.
module choose42(
 input logic clk,reset,clear,push,start,
 input logic [1:0] plane,
 input logic [224:0] costs,
 input logic [13:0] center,previous,east,south,
 input logic has_east,has_south,
 input logic [3:0] length,
 output logic done,output logic [13:0] picked
);
 typedef enum logic[3:0] {IDLE,VECTOR,LEFT,RIGHT,DOWN,ADD,SORT,FINAL,OUT} state_t;
 state_t state;
 logic [27:0] luma[0:8],chroma[0:8];
 always_ff @(posedge clk)begin
    for(integer i=0;i<9;i++)begin
       if(clear)begin luma[i]<=0;chroma[i]<=0;end
       else if(push)begin
          if(plane==0)luma[i]<=luma[i]+28'(costs[i*25+:25]);
          else chroma[i]<=chroma[i]+28'(costs[i*25+:25]);
       end
    end
 end
 function automatic [5:0] price(input logic [13:0] a,b);
    logic signed [7:0] dx,dy;
    logic [6:0] x,y,least;
    logic [7:0] d;
    logic [5:0] exponent;
    begin
       dx=$signed(a[6:0])-$signed(b[6:0]);
       dy=$signed(a[13:7])-$signed(b[13:7]);
       x=dx[7]?-dx[6:0]:dx[6:0];y=dy[7]?-dy[6:0]:dy[6:0];
       least=x<y?x:y;
       d={1'b0,x}+{1'b0,y};
       exponent=d[5]?5:d[4]?4:d[3]?3:d[2]?2:d[1]?1:0;
       price=d==0?0:b==0?4:d>63?63:
          6'd6+exponent+6'(exponent>3)+(least==0?6'd0:least==1?6'd2:exponent+6'd1)-6'(x==y);
    end
 endfunction
 logic [3:0] probe,idx;
 // Center first, then x-major y-minor. Strict comparisons keep earlier ties.
 always_comb case(probe)
   0:idx=4;1:idx=0;2:idx=3;3:idx=6;4:idx=1;5:idx=7;6:idx=2;7:idx=5;default:idx=8;
 endcase
 wire signed [7:0] vx=$signed(center[6:0])+
      (idx==0||idx==3||idx==6?-8'sd1:idx==2||idx==5||idx==8?8'sd1:8'sd0);
 wire signed [7:0] vy=$signed(center[13:7])+(idx<3?-8'sd1:idx>5?8'sd1:8'sd0);
 logic [13:0] v;
 wire [5:0] bits=price(state==LEFT?previous:v,state==LEFT?v:state==RIGHT?east:south);
 logic [7:0] rate;
 logic valid;
 logic [27:0] y,uv;
 logic [29:0] cost,limit,top,next_top;
 logic [29:0] full,top_full,next_full;
 logic [13:0] top_mv,next_mv;
 wire [29:0] y_price={2'd0,y}+{11'd0,rate,11'd0};
 wire [29:0] bias={19'd0,length,7'd0};
 always_ff @(posedge clk)begin
    done<=0;
    if(reset)state<=IDLE;
    else case(state)
       IDLE:if(start)begin
          state<=VECTOR;probe<=0;
          top<='1;next_top<='1;top_full<='1;next_full<='1;
       end
       VECTOR:begin
          v<={vy[6:0],vx[6:0]};
          valid<=vx>=-63&&vx<=63&&vy>=-63&&vy<=63;
          y<=luma[idx];uv<=chroma[idx];state<=LEFT;
       end
       LEFT:begin rate<={2'd0,bits};valid<=valid&&bits!=63;state<=RIGHT;end
       RIGHT:begin
          if(has_east)begin rate<=rate+8'(bits);valid<=valid&&bits!=63;end
          state<=DOWN;
       end
       DOWN:begin
          if(has_south)begin rate<=rate+8'(bits);valid<=valid&&bits!=63;end
          state<=ADD;
       end
       ADD:begin cost<=y_price;full<=y_price+30'(uv);state<=SORT;end
       SORT:begin
          if(probe==0)begin limit<=cost;top_full<='1;next_full<='1;end
          else if(valid&&cost+bias<limit)begin
             if(cost<top)begin
                next_top<=top;next_full<=top_full;next_mv<=top_mv;
                top<=cost;top_full<=full;top_mv<=v;
             end else if(cost<next_top)begin
                next_top<=cost;next_full<=full;next_mv<=v;
             end
          end
          probe<=probe+1'b1;
          state<=probe==8?FINAL:VECTOR;
       end
       FINAL:begin
          // Saturate empty slots above the legal total before adding bias.
          if(!next_full[29]&&next_full<top_full&&next_full+bias<limit+30'(chroma[4]))picked<=next_mv;
          else if(!top_full[29]&&top_full+bias<limit+30'(chroma[4]))picked<=top_mv;
          else picked<=center;
          state<=OUT;
       end
       OUT:begin done<=1;state<=IDLE;end
       default:state<=IDLE;
    endcase
 end
endmodule
