`timescale 1ns/1ps
// Synthetic RGGB sensor at the CSI video output. One pixel pair every two
// codec clocks, 1014 pairs before horizontal blanking. Match the existing
// 27-pair crop at either edge and the calibrated per-channel gains.
module imx477_pattern (
    input wire clk, reset,
    output wire [23:0] raw,
    output wire raw_valid, raw_sof, raw_eol
);
    reg [11:0] column = 0;
    reg [15:0] line = 0;
    reg [5:0] marker = 0;
    always @(posedge clk) begin
        if (reset) begin
            column <= 0;
            line <= 0;
            marker <= 0;
        end else if (column == (line == 2332 ? 2571 : 2678)) begin
            column <= 0;
            if (line == 2332) begin
                line <= 0;
                marker <= marker == 59 ? 0 : marker + 1'b1;
            end else line <= line + 1'b1;
        end else column <= column + 1'b1;
    end
    assign raw_valid = !reset && line < 1080 && column < 2028 && !column[0];
    assign raw_sof = raw_valid && line == 0 && column == 0;
    assign raw_eol = raw_valid && column == 2026;

    // Eight bars in sensor coordinates. A 32x32 patch advances 32 pixels
    // per frame across the full cropped width, toggling all three channels.
    wire [9:0] pair_x = column[10:1] - 10'd27;
    wire invert = line[11:5] == 7'd16 && pair_x[9:4] == marker;
    wire [2:0] color = ~column[10:8] ^ {3{invert}};
    // White and black are (201,201,201) and (28,28,28) after calibration.
    wire [11:0] red   = color[1] ? 12'd3328 : 12'd688;
    wire [11:0] green = color[2] ? 12'd3472 : 12'd704;
    wire [11:0] blue  = color[0] ? 12'd1408 : 12'd416;
    assign raw = line[0] ? {blue,green} : {green,red};
endmodule
