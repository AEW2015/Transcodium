`timescale 1ns/1ps
// Match block_cutoff() in control.h, using source pixels with the left
// sample in bits 7:0. Accept y=0..15 in order, with arbitrary valid gaps.
// The result updates seven rising edges after accepting row 15 and holds
// through the next block. Selection of inter vs. key is external.
(* use_dsp = "no" *)
module block_cutoff (
    input  logic clk, reset, valid,
    input  logic [3:0] y,
    input  logic [127:0] pixels,
    output logic [6:0] cutoff
);
    logic [3:0] y0, y1;
    logic [1:0] group2, group3, group4;
    logic v0, v1, v2, v3, v4, v5, v6;
    logic [8:0] pairs [0:7];
    logic [9:0] row_sum [0:3];
    logic [11:0] cell_sum [0:3];
    logic [11:0] low [0:1], high [0:1];
    logic [12:0] half_sum [0:1];
    logic [11:0] row_lo, row_hi, block_lo, block_hi, span;
    logic [13:0] total, top;
    logic signed [12:0] diff3, diff4;
    logic signed [14:0] dx, dy;
    logic coherent;

    // Each valid group of four rows yields four 4x4 cells. A row with
    // y[1:0] == 0 initializes the accumulators even after a partial reset.
    always_ff @(posedge clk) begin
        v0 <= !reset && valid;
        v1 <= !reset && v0;
        v2 <= !reset && v1 && &y1[1:0];
        v3 <= !reset && v2;
        v4 <= !reset && v3;
        v5 <= !reset && v4 && &group4;
        v6 <= !reset && v5;
        y0 <= y;
        y1 <= y0;
        group2 <= y1[3:2];
        group3 <= group2;
        group4 <= group3;
        for (int i=0; i<8; i++)
            pairs[i] <= {1'b0,pixels[16*i+:8]} + {1'b0,pixels[16*i+8+:8]};
        for (int i=0; i<4; i++) begin
            row_sum[i] <= {1'b0,pairs[2*i]} + {1'b0,pairs[2*i+1]};
            if (v1)
                cell_sum[i] <= (y1[1:0]==0 ? 12'd0 : cell_sum[i]) + {2'b0,row_sum[i]};
        end
    end

    // Compare and sum the four cells with a two-level reduction.
    for (genvar i=0; i<2; i++) begin : halves
        wire [11:0] a = cell_sum[2*i];
        wire [11:0] b = cell_sum[2*i+1];
        always_ff @(posedge clk) begin
            low[i] <= a < b ? a : b;
            high[i] <= a > b ? a : b;
            half_sum[i] <= {1'b0,a} + {1'b0,b};
        end
    end
    always_ff @(posedge clk) begin
        diff3 <= $signed({1'b0,cell_sum[3]}) - $signed({1'b0,cell_sum[0]});
        diff4 <= diff3;
        total <= {1'b0,half_sum[0]} + {1'b0,half_sum[1]};
        row_lo <= low[0] < low[1] ? low[0] : low[1];
        row_hi <= high[0] > high[1] ? high[0] : high[1];
        if (v4) begin
            if (group4==0 || row_lo<block_lo) block_lo <= row_lo;
            if (group4==0 || row_hi>block_hi) block_hi <= row_hi;
            if (group4==0) top <= total;
            dx <= (group4==0 ? 15'sd0 : dx) + 15'(diff4);
            dy <= $signed({1'b0,total}) - $signed({1'b0,top});
        end
        span <= block_hi - block_lo;
        coherent <= dx>=15'sd1536 || dx<=-15'sd1536 ||
                    dy>=15'sd1536 || dy<=-15'sd1536;
        if (reset) cutoff <= 7'd56;
        else if (v6) cutoff <= span<160 ? 7'd64 :
                               span>=640 && coherent ? 7'd48 : 7'd56;
    end
endmodule
