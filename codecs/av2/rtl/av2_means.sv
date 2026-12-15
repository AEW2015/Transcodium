`timescale 1ns/1ps
// Consume imx477_av1_source's four-byte planar raster words. Hold the camera's
// source verdict until the final block is drained. Reset at each new frame.
// The caller must abort and reset on invalid, which pulses on a malformed beat.
module av2_means (
    input logic clk, reset,
    input logic pixel_valid,
    output logic pixel_ready,
    input logic [1:0] pixel_plane,
    input logic [10:0] pixel_x, pixel_y,
    input logic [31:0] pixel_data,
    output logic invalid, complete, block_valid,
    input logic block_ready,
    output logic [23:0] means
);
    // Planes may interleave within a 16-line band. Require each one in
    // raster order, including the last 8 Y and 4 UV padding lines.
    logic [10:0] next_x [0:2], next_y [0:2];
    logic [2:0] done;
    logic [6:0] filled;
    logic [4:0] sb_x, sb_y;
    logic [3:0] sub;
    wire [1:0] p = pixel_plane == 3 ? 0 : pixel_plane;
    wire [6:0] released = {sb_y,2'b0};
    assign complete = filled == 68;
    assign pixel_ready = !reset && filled != released + 7'd8;
    wire take = pixel_valid && pixel_ready;
    wire position_ok = pixel_plane != 3 && !complete && !done[p] &&
                       pixel_x == next_x[p] && pixel_y == next_y[p];
    assign invalid = take && !position_ok;
    wire line_end = pixel_x == (p == 0 ? 1916 : 956);
    wire first_row = p == 0 ? ~|pixel_y[3:0] : ~|pixel_y[2:0];
    wire final_row = p == 0 ? &pixel_y[3:0] : &pixel_y[2:0];
    wire [2:0] finished = done | (3'b001 << p);
    always_ff @(posedge clk) begin
        if (reset) begin
            filled <= 0;
            done <= 0;
            for (int i = 0; i < 3; i++) begin
                next_x[i] <= 0;
                next_y[i] <= 0;
            end
        end else if (take && position_ok) begin
            next_x[p] <= line_end ? 0 : pixel_x + 11'd4;
            if (line_end) next_y[p] <= pixel_y + 1'b1;
            if (line_end && final_row) begin
                done <= &finished ? 0 : finished;
                if (&finished) filled <= filled + 1'b1;
            end
        end
    end

    // Horizontal accumulation. The independent planes may take turns even
    // between consecutive words of the same block row. No input pixels stored.
    logic word_valid, word_first, word_final, top, bottom;
    logic [1:0] plane;
    logic [6:0] col;
    logic [2:0] slot;
    logic [9:0] four;
    logic [11:0] left [0:2];
    wire [11:0] horizontal = (word_first ? 12'd0 : left[plane]) + {2'b0,four};
    always_ff @(posedge clk) begin
        word_valid <= !reset && take && position_ok;
        word_first <= p == 0 ? ~|pixel_x[3:2] : !pixel_x[2];
        word_final <= p == 0 ? &pixel_x[3:2] : pixel_x[2];
        top <= first_row;
        bottom <= final_row;
        plane <= p;
        col <= p == 0 ? pixel_x[10:4] : pixel_x[9:3];
        slot <= filled[2:0];
        four <= 10'(pixel_data[7:0]) + 10'(pixel_data[15:8]) +
                10'(pixel_data[23:16]) + 10'(pixel_data[31:24]);
        if (word_valid) left[plane] <= horizontal;
    end

    // One sum per plane and column. The next read of this location is at
    // least 120 block columns away. Seed rounding bias on the first line.
    (* ram_style = "block" *) logic [15:0] partial [0:511];
    logic [15:0] previous;
    logic [11:0] line_sum;
    logic row_valid, row_first, row_final;
    logic [1:0] row_plane;
    logic [9:0] row_addr;
    wire [15:0] bias = row_plane == 0 ? 16'd128 : 16'd32;
    wire [15:0] total = (row_first ? bias : previous) + {4'b0,line_sum};
    always_ff @(posedge clk) begin
        row_valid <= !reset && word_valid && word_final;
        row_first <= top;
        row_final <= bottom;
        row_plane <= plane;
        row_addr <= {slot,col};
        line_sum <= horizontal;
        if (word_valid && word_final) previous <= partial[{plane,col}];
        if (row_valid) partial[{row_plane,row_addr[6:0]}] <= total;
    end

    // Delay availability until the last plane's mean has reached the ring.
    // Signal complete immediately on the final input, independently of drains.
    logic [6:0] filled_d, committed;
    wire [6:0] read_y = {sb_y,sub[3],sub[1]};
    wire [9:0] addr = {read_y[2:0],sb_x,sub[2],sub[0]};
    wire load = !reset && (!block_valid || block_ready) && read_y < committed;
    for (genvar i = 0; i < 3; i++) begin : ring
        (* ram_style = "block" *) logic [7:0] data [0:1023];
        always_ff @(posedge clk) begin
            if (row_valid && row_final && row_plane == i)
                data[row_addr] <= i == 0 ? total[15:8] : total[13:6];
            if (load) means[i*8+:8] <= data[addr];
        end
    end
    // Read each SB64 in Morton order. A stalled output lives in the read
    // register, so its ring location can be reused as soon as it is loaded.
    always_ff @(posedge clk) begin
        if (reset) begin
            filled_d <= 0;
            committed <= 0;
            block_valid <= 0;
            sb_x <= 0;
            sb_y <= 0;
            sub <= 0;
        end else begin
            filled_d <= filled;
            committed <= filled_d;
            if (!block_valid || block_ready) block_valid <= load;
            if (load) begin
                sub <= sub + 1'b1;
                if (&sub) begin
                    sb_x <= sb_x == 29 ? 0 : sb_x + 1'b1;
                    if (sb_x == 29) sb_y <= sb_y + 1'b1;
                end
            end
        end
    end
endmodule
