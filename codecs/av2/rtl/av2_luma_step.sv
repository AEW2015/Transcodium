`timescale 1ns/1ps
// Promote an exposure step before the first 16x16 luma block is available.
// Sample one byte of each accepted Y word in the top eight lines. Compare
// 4 x 960 samples with the preceding picture, using signed differences.
// A local change (e.g. a hand near one corner) need not trigger a refresh.
module av2_luma_step (
    input logic clk, clear, accept,
    input logic [10:0] x, y,
    input logic [7:0] sample,
    output logic promote
);
    localparam logic signed [18:0] LIMIT = 19'sd15360; // 16 * 8 * 120
    logic [17:0] sums [0:3], previous [0:3];
    logic [3:0] take, rising, falling;
    logic [7:0] value;
    logic last, compare, decide;
    // The first picture after reset or a fault is always a key. Remember
    // only the regional sums across pictures. Invalid history is ignored
    // on that forced key, then replaced before its first block.
    always_ff @(posedge clk) begin
        if (clear) begin
            take <= 0;
            last <= 0;
            compare <= 0;
            decide <= 0;
        end else begin
            for (int i = 0; i < 4; i++)
                take[i] <= accept && y < 8 && int'(x) >= 480*i && int'(x) < 480*(i+1);
            value <= sample;
            last <= accept && y == 7 && x == 1916;
            compare <= last;
            decide <= compare;
        end
    end
    for (genvar i = 0; i < 4; i++) begin : band
        wire signed [18:0] delta = $signed({1'b0,sums[i]}) - $signed({1'b0,previous[i]});
        always_ff @(posedge clk) begin
            if (clear) sums[i] <= 0;
            else if (take[i]) sums[i] <= sums[i] + 18'(value);
            if (compare && !clear) begin
                rising[i] <= delta >= LIMIT;
                falling[i] <= delta <= -LIMIT;
                previous[i] <= sums[i];
            end
        end
    end
    assign promote = decide && ((&rising) || (&falling));
endmodule
