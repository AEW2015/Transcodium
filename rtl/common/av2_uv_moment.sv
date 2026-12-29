`timescale 1ns/1ps
// Raster input. Each sample contributes 64 times its orthogonal basis
// projection. Replicate the final visible line in a 4-row bottom band.
module av2_uv_moment #(parameter int COLS=20,ROWS=15,AW=$clog2(COLS*ROWS))(
    input wire clk,take,fetch,neutral,
    input wire [1:0] plane,
    input wire [2:0] row,
    input wire end_segment,half_band,
    input wire [$clog2(COLS)-1:0] column,
    input wire [AW-1:0] write_addr,read_addr,
    input wire [11:0] segment,
    input wire [31:0] samples,
    output wire [79:0] moment
);
    logic signed [8:0] weight;
    always_comb case(row)
       0:weight=89; 1:weight=75; 2:weight=50; 3:weight=half_band ? -214 : 18;
       4:weight=-18; 5:weight=-50; 6:weight=-75; default:weight=-89;
    endcase
    logic signed [19:0] partial[0:COLS-1], horizontal[0:COLS-1];
    logic [31:0] first;
    // Raster issue order means adjacent updates to a column are at
    // least 2*COLS clocks apart. The first block fetched after load is
    // top left, so writes of the final columns can drain concurrently.
    wire put=take && plane!=0 && end_segment;
    logic [5:0] valid13=0;
    logic [5:0] end13,plane13;
    logic [3:0] pad13,zero13;
    logic [$clog2(COLS)-1:0] col13[0:4];
    logic [AW-1:0] addr13[0:5];
    logic signed [8:0] tap13;
    logic [11:0] seg13;
    logic signed [19:0] vertical13[1:4];
    logic signed [16:0] product13[0:3];
    logic signed [19:0] left13,right13,dot13,row13,oldx13,oldy13;
    logic [39:0] final13;
    for(genvar k=0;k<4;k++)begin: pair
        localparam logic signed [7:0] K=k==0 ? 89 : k==1 ? 75 : k==2 ? 50 : 18;
        logic signed [8:0] delta;
        always_ff @(posedge clk)begin
            delta<=$signed({1'b0,first[8*k+:8]})-$signed({1'b0,samples[8*(3-k)+:8]});
            product13[k]<=delta*K;
        end
    end
    wire signed [19:0] updated=oldy13+vertical13[4];
    wire signed [19:0] right=oldx13+row13;
    always_ff @(posedge clk)begin
        if(take && plane!=0 && !end_segment)first<=samples;
        valid13<={valid13[4:0],put};
        end13<={end13[4:0],row==7 || half_band};
        plane13<={plane13[4:0],plane[1]};
        zero13<={zero13[2:0],row==0};
        pad13<={pad13[2:0],half_band};
        col13[0]<=column;
        addr13[0]<=write_addr;
        for(int i=1;i<=4;i++)col13[i]<=col13[i-1];
        for(int i=1;i<=5;i++)addr13[i]<=addr13[i-1];
        tap13<=weight;
        seg13<=segment;
        vertical13[1]<=$signed({1'b0,seg13})*tap13;
        for(int i=2;i<=4;i++)vertical13[i]<=vertical13[i-1];
        left13<=20'(product13[0])+20'(product13[1]);
        right13<=20'(product13[2])+20'(product13[3]);
        dot13<=left13+right13;
        row13<=dot13+(pad13[3] ? dot13<<<2 : 0);
        oldx13<=zero13[3] ? 0 : horizontal[col13[3]];
        oldy13<=zero13[3] ? 0 : partial[col13[3]];
        if(valid13[4])begin
            partial[col13[4]]<=updated;
            horizontal[col13[4]]<=right;
        end
        final13<={right,updated};
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk)begin
        if(put && row!=0)
            for(int i=0;i<5;i++)assert(!valid13[i] || column!=col13[i]);
        if(fetch)
            for(int i=0;i<6;i++)assert(!valid13[i] || !end13[i] || read_addr!=addr13[i]);
    end
`endif
    for(genvar c=0;c<2;c++)begin: banks
        (* syn_ramstyle="block_ram" *) logic [39:0] ram[0:COLS*ROWS-1];
        logic [39:0] q;
        always_ff @(posedge clk)begin
            if(valid13[5] && plane13[5]==1'(c) && end13[5]) ram[addr13[5]]<=final13;
            if(fetch)q<=ram[read_addr];
        end
        assign moment[40*c+:40]=neutral ? 0:q;
    end
endmodule
