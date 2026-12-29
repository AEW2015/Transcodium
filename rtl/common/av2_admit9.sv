`timescale 1ns/1ps
// Inputs are sampled after the previous packet commit. Queue occupancy is in
// thirtieths of a byte. Keep 32 bytes per future picture, as in the tile.
// cap is an estimate of vector bits. Packet measurement remains necessary.
module av2_admit9(
 input logic [13:0] balance,rate,
 input logic [4:0] age,slots,
 input logic [18:0] queued,
 input logic [13:0] cap,
 input logic scaled,
 output logic allow_motion,
 output logic [14:0] minimum
);
 wire [13:0] reserve = scaled ? 14'd64 + ((cap+14'd7)>>3) : 14'd210;
 wire [14:0] tail = {5'd0,(5'd29-age),5'd0};
 assign minimum = tail + {1'b0,reserve};
 wire [19:0] charged = {1'b0,queued}+(20'(reserve)<<5)-(20'(reserve)<<1);
 wire [19:0] capacity = 20'(rate)*20'(slots);
 assign allow_motion = age>0 && age<30 && {1'b0,balance}>=minimum && charged<=capacity;
endmodule
