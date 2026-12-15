`timescale 1ns/1ps
// 32 by 32 cells, each holding two rows of 64 pixels. Raster input writes
// row pairs. A 64x64 superblock reads one column. Exchange the axes for
// the next stripe so the same BRAM can be reused one column at a time.
// The two unused columns 30 and 31 hold the next stripe's first four rows.
module strip_store (
    input logic clk, reset,
    input logic pixel_valid,
    output logic pixel_ready,
    input logic [1:0] pixel_plane,
    input logic [10:0] pixel_x, pixel_y,
    input logic [31:0] pixel_data,
    output logic invalid, complete,
    input logic [10:0] block_x, block_y,
    output logic block_available,
    input logic release_strip,

    // One start per plane. Return 16 Y rows or one chroma mean.
    input logic start,
    input logic [1:0] plane,
    output logic row_valid,
    output logic [127:0] pixels
);
    function automatic logic [12:0] address(input logic [10:0] x, y);
        logic [4:0] pair_index;
        pair_index = y[5:1] - 5'd2;
        return y[6] ? {x[10:6], pair_index, y[0], x[5:4]}
                    : {pair_index, x[10:6], y[0], x[5:4]};
    endfunction

    logic [6:0] filled, released;
    logic [2:0] plane_done;
    logic [10:0] next_x [0:2], next_y [0:2];
    // Prevent chroma from getting two stripes ahead. For Y, the next
    // stripe may use only the two spare columns and those already retired.
    wire full = filled == released + 7'd8;
    wire waiting = pixel_plane == 0 && filled[6:2] != released[6:2] &&
                   next_y[0][5:1] >= 5'd2 && next_y[0][5:1] - 5'd2 >= block_x[10:6];
    assign complete = filled == 68;
    assign pixel_ready = !reset && !full && !waiting;
    assign block_available = filled > block_y[10:4];
    wire [1:0] p = pixel_plane == 3 ? 0 : pixel_plane;
    wire valid_position = pixel_plane != 3 && !complete && !plane_done[p] &&
                          pixel_x == next_x[p] && pixel_y == next_y[p];
    wire accept = pixel_valid && pixel_ready;
    assign invalid = accept && !valid_position;
    wire line_end = pixel_x == (p == 0 ? 1916 : 956);
    wire plane_end = line_end && (p == 0 ? &pixel_y[3:0] : &pixel_y[2:0]);
    wire [2:0] finished = plane_done | (3'b001 << p);

    // Accumulate four chroma samples at a time down eight rows. Partial
    // sums for a given column are separated by at least one complete line.
    // The two half-blocks may be interleaved with a different plane.
    // Because the predictor is constant, round(avg(C - P)) = round(avg(C)) - P.
    (* ram_style = "distributed" *) logic [12:0] partial [0:511];
    logic [12:0] left [0:1];
    logic [8:0] col;
    logic [2:0] row, write_slot;
    logic [9:0] four;
    logic uv_valid;
    wire [12:0] half_sum = (row == 0 ? 13'd0 : partial[col]) + 13'(four);
    wire [13:0] rounded = 14'(left[col[8]]) + 14'(half_sum) + 14'd32;
    logic put;
    logic [10:0] put_addr;
    logic [7:0] put_mean;
    always_ff @(posedge clk) begin
        uv_valid <= !reset && accept && valid_position && p != 0;
        col <= {p[1],pixel_x[9:2]};
        row <= pixel_y[2:0];
        write_slot <= filled[2:0];
        four <= 10'(pixel_data[7:0]) + 10'(pixel_data[15:8]) +
                10'(pixel_data[23:16]) + 10'(pixel_data[31:24]);
        if (uv_valid) begin
            partial[col] <= half_sum;
            if (!col[0]) left[col[8]] <= half_sum;
        end
        put <= !reset && uv_valid && &row && col[0];
        put_addr <= {write_slot,col[8:1]};
        put_mean <= rounded[13:6];
    end

    // The four luma banks have independent 32-bit write enables.
    // A read yields one aligned luma row.
    logic [12:0] wr_addr;
    logic [10:0] rd_y;
    wire [12:0] rd_addr = address(block_x, rd_y);
    logic [31:0] wr_data;
    logic [3:0] wr_en;
    logic [127:0] fetched;
    always_ff @(posedge clk) begin
        wr_addr <= address(pixel_x, pixel_y);
        wr_en <= !reset && accept && valid_position && p == 0 ? (4'b1 << pixel_x[3:2]) : 0;
        wr_data <= pixel_data;
    end
    logic [4:0] rows_left;
    wire reading = rows_left != 0;
    for (genvar bank=0; bank<4; bank++) begin : banks
        (* ram_style = "block" *) logic [31:0] ram [0:8191];
        always_ff @(posedge clk) begin
            if (wr_en[bank]) ram[wr_addr] <= wr_data;
            if (reading) fetched[bank*32+:32] <= ram[rd_addr];
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            filled <= 0;
            released <= 0;
            plane_done <= 0;
            for (int i=0; i<3; i++) begin
                next_x[i] <= 0;
                next_y[i] <= 0;
            end
        end else begin
            if (accept && valid_position) begin
                next_x[p] <= line_end ? 0 : pixel_x + 11'd4;
                if (line_end) next_y[p] <= pixel_y + 1'b1;
                if (plane_end) begin
                    plane_done <= finished;
                    if (&finished) begin
                        plane_done <= 0;
                        filled <= filled + 1'b1;
                    end
                end
            end
            if (release_strip) begin
                released <= released + 7'd4;
            end
        end
    end

    (* ram_style = "block" *) logic [7:0] means [0:2047];
    logic [10:0] mean_addr;
    logic [7:0] mean_q;
    always_ff @(posedge clk) begin
        if (put) means[put_addr] <= put_mean;
        if (reading && plane != 0) mean_q <= means[mean_addr];
    end
    logic fetched_valid;
    always_ff @(posedge clk) begin
        if (reset) begin
            rows_left <= 0;
            fetched_valid <= 0;
            row_valid <= 0;
        end else begin
            if (start) begin
                rows_left <= plane == 0 ? 16 : 1;
                rd_y <= block_y;
                mean_addr <= {block_y[6:4],plane[1],block_x[10:4]};
            end else if (reading) begin
                rows_left <= rows_left - 1'b1;
                rd_y <= rd_y + 1'b1;
            end
            fetched_valid <= reading;
            row_valid <= fetched_valid;
            pixels <= plane == 0 ? fetched : {120'd0,mean_q};
        end
    end
endmodule
