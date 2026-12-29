`timescale 1ns/1ps
// Packet-at-frame-start model. All service and queue values are in 1/30 bytes.
// session initializes the GOP. reset on the tile can reload a reference without
// resetting this ledger. Only an accepted native packet changes the balance.
module av2_channel(
    input logic [13:0] cap34,input logic load34,
    input logic clk,session,commit,
    input logic [13:0] rate,
    input logic [4:0] slots,
    input logic [15:0] bytes,
    output logic [13:0] balance,
    output logic [4:0] age,
    output logic [18:0] queued,room,
    output logic failed
);
    wire [18:0] capacity=19'(rate)*19'(slots);
    wire [20:0] arrival=21'(queued)+21'(bytes)*21'd30;
    assign room=capacity>queued ? capacity-queued : 0;
    always_ff @(posedge clk) begin
        if(session) begin
            balance<=rate;age<=0;queued<=0;failed<=0;
        end else if(load34 && age==0) begin
            balance<=cap34;
        end else if(commit) begin
            if(age>=30 || bytes>16'(balance) || arrival>21'(capacity)) failed<=1;
            balance<=bytes>=16'(balance) ? 0 : balance-bytes[13:0];
            age<=age+1'b1;
            queued<=arrival<=21'(rate) ? 0 : 19'(arrival)-19'(rate);
        end
    end
endmodule
