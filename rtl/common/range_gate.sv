`timescale 1ns/1ps
// Consume all 300 integer search winners. The last asserted input must
// coincide with cell 299. Wide is valid starting the following cycle.
module range_gate(
    input wire clk,reset,valid,last,
    input wire signed [5:0] dx,dy,
    output logic done,wide,fault,
    output logic [8:0] far_count
);
    logic [8:0] count;
    wire [5:0] ax=dx[5] ? -dx : dx;
    wire [5:0] ay=dy[5] ? -dy : dy;
    wire remote=(ax+ay)>6'd15;
    wire [8:0] total=far_count+9'(remote);
    always_ff @(posedge clk) begin
        if(reset)begin
            done<=0;wide<=0;fault<=0;count<=0;far_count<=0;
        end else if(valid)begin
            if(done || last!=(count==299) || ax>16 || ay>16)fault<=1;
            if(!done)begin
                count<=count+1'b1;
                far_count<=total;
                if(last)begin done<=1;wide<=total>=64;end
            end
        end
    end
endmodule
