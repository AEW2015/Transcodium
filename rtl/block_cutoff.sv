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
    logic [8:0] pairs [0:7];
    logic [11:0] cell_sum [0:3];
    logic [3:0] y0;
    logic v0, emit;
    logic [1:0] group;
    logic [2:0] tail;
    logic [35:0] pending;

    always_ff @(posedge clk) begin
        v0 <= !reset && valid;
        y0 <= y;
        for (int i = 0; i < 8; i++)
            pairs[i] <= {1'b0,pixels[16*i+:8]} + {1'b0,pixels[16*i+8+:8]};
        if (v0) begin
            for (int i = 0; i < 4; i++)
                cell_sum[i] <= (y0[1:0] == 0 ? 12'd0 : cell_sum[i])
                               + 12'(pairs[2*i]) + 12'(pairs[2*i+1]);
            if (&y0[1:0])
                group <= y0[3:2];
        end
        emit <= !reset && v0 && (&y0[1:0]);
        tail <= reset ? 3'b0 : {tail[1:0],emit};
        if (emit)
            pending <= {cell_sum[3],cell_sum[2],cell_sum[1]};
    end

    // Consecutive four-row groups finish at least four clocks apart.
    // Visit the four completed cells in column order on cycles +2 to +5.
    wire [11:0] sample = (cell_sum[0]    & {12{emit}})    |
                         (pending[11:0] & {12{tail[0]}}) |
                         (pending[23:12] & {12{tail[1]}}) |
                         (pending[35:24] & {12{tail[2]}});
    wire scanning = emit || (|tail);
    wire first = emit && group == 0;
    logic [11:0] block_lo, block_hi, span;
    logic [14:0] dx, dy;
    logic coherent, v5, v6;

    // Each gradient has four positive terms and four negative terms.
    // The 12-bit complement implements 4095 - sample. Starting the sums
    // at 4 makes the final bias 4 + 4*4095 = 16384, so the comparison
    // constants have nine zero low bits. Each direction uses one adder.
    localparam logic [14:0] INITIAL_SUM = 15'd4;
    localparam logic [14:0] NEGATIVE_LIMIT = 15'd16384 - 15'd1536;
    localparam logic [14:0] POSITIVE_LIMIT = 15'd16384 + 15'd1536;
    wire [11:0] horizontal_term = sample ^ {12{emit}};
    wire [11:0] vertical_term = sample ^ {12{group == 0}};

    always_ff @(posedge clk) begin
        if (scanning) begin
            if (first || sample < block_lo) block_lo <= sample;
            if (first || sample > block_hi) block_hi <= sample;
            if (emit || tail[2])
                dx <= (first ? INITIAL_SUM : dx) + {3'b0,horizontal_term};
            if (group == 0 || group == 3)
                dy <= (first ? INITIAL_SUM : dy) + {3'b0,vertical_term};
        end
        v5 <= !reset && tail[2] && group == 3;
        v6 <= !reset && v5;
        span <= block_hi - block_lo;
        coherent <= dx <= NEGATIVE_LIMIT || dx >= POSITIVE_LIMIT ||
                    dy <= NEGATIVE_LIMIT || dy >= POSITIVE_LIMIT;
        if (reset) cutoff <= 7'd56;
        else if (v6) cutoff <= span < 160 ? 7'd64 :
                               span >= 640 && coherent ? 7'd48 : 7'd56;
    end
endmodule
