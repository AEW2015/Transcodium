`timescale 1ns/1ps
// Seven slots of 16 Y + 8 Cb + 8 Cr lines. Within one slot each plane
// arrives in raster order. The planes can be interleaved (including pad).
// A completed slot stays live until the whole superblock row retires.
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

    // One start per plane. Return all 16 or 8 sample rows consecutively.
    input logic start,
    input logic [1:0] plane,
    output logic row_valid,
    output logic [127:0] pixels
);
    localparam int SLOT = 1920 + 480 + 480; // 128-bit vectors
    localparam int SLOTS = 7;
    logic [6:0] filled, released;
    logic [2:0] head, tail, plane_done;
    logic [10:0] next_x [0:2], next_y [0:2];
    wire full = filled == released + 7'(SLOTS);
    assign complete = filled == 68;
    assign pixel_ready = !reset && !full;
    assign block_available = filled > block_y[10:4];
    wire [1:0] p = pixel_plane == 3 ? 0 : pixel_plane;
    wire valid_position = pixel_plane != 3 && !complete && !plane_done[p] &&
                          pixel_x == next_x[p] && pixel_y == next_y[p];
    wire accept = pixel_valid && pixel_ready;
    assign invalid = accept && !valid_position;
    wire line_end = pixel_x == (p == 0 ? 1916 : 956);
    wire plane_end = line_end && (p == 0 ? &pixel_y[3:0] : &pixel_y[2:0]);
    wire [2:0] finished = plane_done | (3'b001 << p);

    // The four banks have independent 32-bit write enables. A read yields
    // one aligned luma row, or two adjacent blocks' chroma rows.
    logic [14:0] wr_addr, rd_addr;
    logic [31:0] wr_data;
    logic [3:0] wr_en;
    logic [127:0] fetched;
    wire [14:0] wr_offset = p == 0 ? 15'(pixel_y[3:0])*15'd120 :
        (p == 1 ? 15'd1920 : 15'd2400) + 15'(pixel_y[2:0])*15'd60;
    always_ff @(posedge clk) begin
        wr_addr <= 15'(tail)*15'(SLOT) + wr_offset + 15'(pixel_x[10:4]);
        wr_en <= accept && valid_position ? (4'b1 << pixel_x[3:2]) : 0;
        wr_data <= pixel_data;
    end
    logic [4:0] rows_left;
    wire reading = rows_left != 0;
    for (genvar bank=0; bank<4; bank++) begin : banks
        (* ram_style = "block" *) logic [31:0] ram [0:SLOTS*SLOT-1];
        always_ff @(posedge clk) begin
            if (wr_en[bank]) ram[wr_addr] <= wr_data;
            if (reading) fetched[bank*32+:32] <= ram[rd_addr];
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            filled <= 0;
            released <= 0;
            head <= 0;
            tail <= 0;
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
                        tail <= tail == 6 ? 0 : tail + 1'b1;
                    end
                end
            end
            if (release_strip) begin
                released <= released + 7'd4;
                head <= head >= 3 ? head - 3'd3 : head + 3'd4;
            end
        end
    end

    wire [3:0] slot_sum = {1'b0,head} + {2'b0,block_y[5:4]};
    wire [3:0] slot = slot_sum >= 7 ? slot_sum - 4'd7 : slot_sum;
    wire [14:0] rd_offset = plane == 0 ? 15'(block_x[10:4]) :
        (plane == 1 ? 15'd1920 : 15'd2400) + 15'(block_x[10:5]);
    logic fetched_valid;
    always_ff @(posedge clk) begin
        if (reset) begin
            rows_left <= 0;
            fetched_valid <= 0;
            row_valid <= 0;
        end else begin
            if (start) begin
                rows_left <= plane == 0 ? 16 : 8;
                rd_addr <= 15'(slot)*15'(SLOT) + rd_offset;
            end else if (reading) begin
                rows_left <= rows_left - 1'b1;
                rd_addr <= rd_addr + (plane == 0 ? 15'd120 : 15'd60);
            end
            fetched_valid <= reading;
            row_valid <= fetched_valid;
            pixels <= plane != 0 && block_x[4] ? {64'd0,fetched[127:64]} : fetched;
        end
    end
endmodule
