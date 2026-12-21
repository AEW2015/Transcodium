`timescale 1ns/1ps
// LPC7's tiled input writes a single 32-slot circular buffer. Each reader
// owns its cursor until it consumes V. Bursts are never preempted.
module quad_store (
    input logic [3:0] present,
    input logic clk,reset, pixel_valid,
    output logic pixel_ready,
    input logic [1:0] pixel_plane,
    input logic [10:0] pixel_x,pixel_y,
    input logic [31:0] pixel_data,
    output logic invalid,complete,
    output logic [3:0] available, row_valid,
    output logic [127:0] pixels,
    input logic [3:0] start,
    input logic [1:0] plane [0:3]
);
    logic [12:0] filled, retired[0:3];
    logic [3:0] full, request;
    logic [1:0] owner, phase, rr, pick;
    logic [4:0] slot;
    logic [3:0] row;
    logic reading;
    logic [7:0] means [0:63];
    logic [7:0] mean_q;
    logic [13:0] acc;
    wire [6:0] pos = pixel_x[6:0];
    wire [4:0] wr = filled[4:0];
    wire [13:0] sum = (pos[3:0]==0 ? 14'd32 : acc) +
        14'(pixel_data[7:0])+14'(pixel_data[15:8])+14'(pixel_data[23:16])+14'(pixel_data[31:24]);
    for (genvar s=0;s<4;s++) begin : readers
        assign available[s] = filled != retired[s];
        assign full[s] = filled == retired[s]+13'd32;
    end
    assign complete = filled==8160;
    assign pixel_ready = !reset && !complete && !(|(present&full));
    wire accept = pixel_valid && pixel_ready;
    assign invalid = accept && pixel_y != filled[10:0];
    always_ff @(posedge clk) begin
        if (accept && pixel_plane!=0) begin
            acc <= sum;
            if (&pos[3:0]) means[{wr,pos[4]}] <= sum[13:6];
        end
        if (reading) mean_q <= means[{slot,phase[1]}];
    end
    logic [127:0] fetched;
    for (genvar k=0;k<4;k++) begin : lanes
        (* ram_style="block",syn_ramstyle="block_ram" *) logic [31:0] ram [0:511];
        always_ff @(posedge clk) begin
            if (accept && pixel_plane==0 && pos[1:0]==k) ram[{wr,pos[5:2]}] <= pixel_data;
            if (reading) fetched[k*32+:32] <= ram[{slot,row}];
        end
    end
    always_comb begin
        pick=rr;
        for (int j=3;j>=0;j--) if (request[2'(rr+j)]) pick=2'(rr+j);
    end
    logic [3:0] response;
    logic chroma;
    always_ff @(posedge clk) begin
        if (reset) begin
            filled<=0; request<=0; response<=0; row_valid<=0;
            rr<=0; reading<=0;
            for (int n=0;n<4;n++) retired[n]<=0;
        end else begin
            if (accept && pos==95) filled<=filled+1'b1;
            for (int n=0;n<4;n++) if(start[n]) request[n]<=1;
            if (!reading && |request) begin
                owner<=pick; rr<=pick+1'b1;
                slot<=retired[pick][4:0]; phase<=plane[pick];
                request[pick]<=0; reading<=1; row<=0;
            end else if (reading) begin
                row<=row+1'b1;
                if (&row || phase!=0) reading<=0;
                if (phase==2) retired[owner]<=retired[owner]+1'b1;
            end
            response<=reading ? (4'b1 << owner) : 0;
            chroma<=phase!=0;
            row_valid<=response;
            pixels<=chroma ? {120'd0,mean_q} : fetched;
        end
    end
endmodule
