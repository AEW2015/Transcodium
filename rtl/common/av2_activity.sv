`timescale 1ns/1ps
// Local source gradients, independent of prediction and quantization.
// Measure four short differences and two longer ones per 16-pixel row.
module av2_activity(
    input logic clk, reset, valid,
    input logic [127:0] pixels,
    output logic [14:0] energy
);
    logic [3:0] row;
    function automatic [7:0] dist8(input logic [7:0] a,b);
        dist8=a>b?a-b:b-a;
    endfunction
    wire [10:0] short_sum=11'(dist8(pixels[7:0],pixels[15:8]))+
        11'(dist8(pixels[39:32],pixels[47:40]))+
        11'(dist8(pixels[87:80],pixels[95:88]))+
        11'(dist8(pixels[119:112],pixels[127:120]));
    wire [10:0] long_sum=11'(dist8(pixels[23:16],pixels[55:48]))+
        11'(dist8(pixels[71:64],pixels[103:96]));
    always_ff @(posedge clk) begin
        if(reset)begin row<=0;energy<=0;end
        else if(valid)begin
            row<=row+1'b1;
            energy<=(row==0 ? 15'd0 : energy)+15'(short_sum)+15'(long_sum);
        end
    end
endmodule
