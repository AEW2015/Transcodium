`timescale 1ns/1ps
// Optional bridge from matrix13's synchronous map port to the existing
// 15-bit tile MV write port. First read every cell to derive 4x4 group
// flags. Then present the flagged map in the original raster order.
module writer13 (
    input wire clk,reset,start,
    output wire [8:0] map_addr,
    input wire [13:0] map_mv,
    input wire ready,
    output wire valid,mv_write,
    output logic [8:0] mv_addr,
    output wire [14:0] mv_data,
    output wire done
);
    localparam [1:0] IDLE=0,BUILD=1,EMIT=2,FINISH=3;
    logic [1:0] state;
    logic [4:0] col;
    logic [3:0] row;
    logic [13:0] first[0:4],prior3;
    logic [19:0] flags;
    wire [4:0] group_idx={1'b0,row[3:2],2'b0}+{3'b0,row[3:2]}+{2'b0,col[4:2]};
    wire anchor=(col[1:0]==0&&row[1:0]==0);
    function automatic [6:0] delta(input signed [6:0] a,b);
        delta=a>b?a-b:b-a;
    endfunction
    wire [7:0] distance={1'b0,delta(map_mv[6:0],prior3[6:0])}+
                        {1'b0,delta(map_mv[13:7],prior3[13:7])};
    wire special=col==0&&row!=0&&map_mv!=0&&distance>63;
    wire step=state==BUILD||mv_write;
    wire [8:0] next=mv_addr==319?9'd0:mv_addr+1'b1;
    assign map_addr=step?next:mv_addr;
    assign valid=state==EMIT;
    assign mv_write=valid&&ready;
    assign mv_data={!anchor||flags[group_idx],map_mv};
    assign done=state==FINISH;
    always_ff @(posedge clk)begin
        if(reset)begin
            state<=IDLE;mv_addr<=0;row<=0;col<=0;prior3<=0;flags<=0;
        end else begin
            if(start&&(state==IDLE||done))state<=BUILD;
            if(state==BUILD)begin
                if(col==3&&row[1:0]==3)prior3<=map_mv;
                if(anchor)begin
                    first[col[4:2]]<=map_mv;flags[group_idx]<=!special;
                end else if(map_mv!=first[col[4:2]])flags[group_idx]<=0;
            end
            if(step)begin
                if(mv_addr==319)state<=state==BUILD?EMIT:FINISH;
                mv_addr<=next;
                if(col==19)begin col<=0;row<=row+1'b1;end
                else col<=col+1'b1;
            end
        end
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset)begin
        if(start)assert(state==IDLE||done);
        assert(col<=19&&group_idx<20&&mv_addr<320&&map_addr<320);
    end
`endif
endmodule
