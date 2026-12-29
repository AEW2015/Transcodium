`timescale 1ns/1ps
// History follows accepted packets across GOP boundaries. Reset only at
// stream start. Capture mode also accepts over-limit packets to replay a
// measured trace unchanged. Each proposal is checked before commit.
module av2_window9(
    input logic clk,clear,commit,
    input logic [15:0] bytes,
    input logic [13:0] rate,
    input logic [4:0] slots,
    output logic [20:0] rolling,
    output logic [31:0] backlog,
    output logic [19:0] room30,
    output logic fits
);
    logic [15:0] history[0:28];
    logic [4:0] ptr,used;
    wire [15:0] leaving=used==29 ? history[ptr] : 0;
    wire [19:0] cap=20'(rate)*20'(slots);
    wire [19:0] channel=backlog>=32'(cap) ? 0 : cap-backlog[19:0];
    wire [19:0] free_bytes=rolling>=21'(rate) ? 0 : 20'(rate)-rolling[19:0];
    wire [19:0] roll_room=(free_bytes<<5)-(free_bytes<<1);
    wire [20:0] need=(21'(bytes)<<5)-(21'(bytes)<<1);
    wire [31:0] next=backlog+32'(need);
    assign room30=channel<roll_room ? channel : roll_room;
    assign fits=bytes!=0 && need<=21'(room30);
    always_ff @(posedge clk)begin
        if(clear)begin ptr<=0;used<=0;rolling<=0;backlog<=0;end
        else if(commit)begin
            history[ptr]<=bytes;
            ptr<=ptr==28 ? 0 : ptr+1'b1;
            if(used<29)used<=used+1'b1;
            rolling<=rolling+21'(bytes)-21'(leaving);
            backlog<=next>32'(rate) ? next-32'(rate) : 0;
        end
    end
endmodule
