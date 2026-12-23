`timescale 1ns/1ps
// Ring of sixteen blocks. Input is in the same order as the worker.
module strip_store (
    input logic motion_enable, src_ready,
    output logic src_valid,
    output logic [127:0] src_row,
    input logic clk, reset, input logic [12:0] blocks,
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
    logic [12:0] filled, retired;
    wire [3:0] wr = filled[3:0], rd = retired[3:0];
    assign pixel_ready = !reset && filled != retired+13'd16 && !complete;
    assign complete = filled == blocks;
    assign block_available = filled != retired;
    wire accept = pixel_valid && pixel_ready;
    assign invalid = accept && pixel_y != filled[10:0];
    wire [6:0] pos = pixel_x[6:0];
    logic [13:0] acc;
    wire [13:0] sum = (pos[3:0]==0 ? 14'd32 : acc) +
        14'(pixel_data[7:0])+14'(pixel_data[15:8])+14'(pixel_data[23:16])+14'(pixel_data[31:24]);
    logic [7:0] means [0:31];
    logic [7:0] mean_q;
    logic [4:0] rows_left;
    logic [3:0] row;
    wire reading = rows_left != 0;
    logic [127:0] fetched;
    // Priority goes to the codec's original read stage. The search uses
    // spare cycles of that same port. Two credits include the outstanding
    // synchronous read. Its matching row is saved even if the codec preempts
    // the following cycle or the selector stops accepting source rows.
    logic [12:0] search_block;
    logic [3:0] search_row;
    logic [127:0] entries [0:1];
    logic head, tail, search_q;
    logic [1:0] occupancy;
    assign src_valid = !reset && occupancy != 0;
    assign src_row = entries[head];
    wire pop = src_valid && src_ready;
    wire [2:0] reserved = 3'(occupancy) + 3'(search_q);
    wire search = !reset && motion_enable && !reading && search_block != filled &&
                  (reserved < 2 || pop);
    wire [7:0] fetch_addr = reading ? {rd,row} : {search_block[3:0],search_row};
    always_ff @(posedge clk) begin
        if (reset) begin
            search_block <= 0; search_row <= 0; search_q <= 0;
            head <= 0; tail <= 0; occupancy <= 0;
        end else begin
            search_q <= search;
            if (search) begin
                search_row <= search_row+1'b1;
                if (&search_row) search_block <= search_block+1'b1;
            end
            occupancy <= occupancy + 2'(search_q) - 2'(pop);
            if (search_q) begin entries[tail] <= fetched; tail <= !tail; end
            if (pop) head <= !head;
`ifdef VERILATOR
            if (reserved > 2 || (search && (search_block < retired || search_block >= filled)))
                $fatal(1,"search source credit violation");
`endif
        end
    end
    for (genvar i=0;i<4;i++) begin : lanes
        (* ram_style="block", syn_ramstyle="block_ram" *) logic [31:0] ram [0:255];
        always_ff @(posedge clk) begin
            if (accept && pixel_plane==0 && pos[1:0]==i) ram[{wr,pos[5:2]}] <= pixel_data;
            if (reading || search) fetched[i*32+:32] <= ram[fetch_addr];
        end
    end
    always_ff @(posedge clk) begin
        if (accept && pixel_plane!=0) begin
            acc <= sum;
            if (&pos[3:0]) means[{wr,pos[4]}] <= sum[13:6];
        end
        if (reading) mean_q <= means[{rd,plane[1]}];
    end
    logic fetched_valid;
    always_ff @(posedge clk) begin
        if (reset) begin
            filled <= 0;
            retired <= 0;
            rows_left <= 0;
            row_valid <= 0;
            fetched_valid <= 0;
        end else begin
            if (accept && pos==95) filled <= filled+1'b1;
            if (start) begin
                rows_left <= plane==0 ? 16 : 1;
                row <= 0;
            end else if (reading) begin
                rows_left <= rows_left-1'b1;
                row <= row+1'b1;
                if (plane==2) retired <= retired+1'b1;
            end
            fetched_valid <= reading;
            row_valid <= fetched_valid;
            pixels <= plane==0 ? fetched : {120'd0,mean_q};
        end
    end
endmodule
