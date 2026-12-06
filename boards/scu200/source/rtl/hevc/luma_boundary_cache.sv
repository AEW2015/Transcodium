`timescale 1ns/1ps
// Retain the bottom and right edges of each addressed component block.
// Adjacent requests along either axis use eight distinct byte banks.
module hevc_luma_boundary_cache #(
    parameter int WIDTH = 64,
    parameter int HEIGHT = 64,
    parameter int BLOCK_LOG2 = 4,
    parameter bit LINE_LOCAL = 0,
    parameter bit REGISTERED_REQUEST = 0
) (
    input logic clk, reset,
    input logic [3:0] write_mask,
    input logic [12:0] write_x, write_y,
    input logic [31:0] write_data,
    input logic request_valid,
    output logic request_ready,
    input logic [12:0] request_x, request_y,
    input logic request_vertical,
    input logic [7:0] request_mask,
    output logic response_valid,
    input logic response_ready,
    output logic [7:0] response_available,
    output logic [63:0] response_samples
);
    localparam int LEFT_HEIGHT = LINE_LOCAL ? (2 << BLOCK_LOG2) : HEIGHT;
    // Power-of-two line pitch permits concatenation instead of multiplying
    // the row bank by 480 words for 3840-wide luma.
    localparam int TOP_PITCH_WORDS = LINE_LOCAL ? 1 << $clog2(WIDTH/8) : WIDTH/8;
    localparam int TOP_WORDS = (LINE_LOCAL ? 4 : HEIGHT >> BLOCK_LOG2) * TOP_PITCH_WORDS;
    localparam int LEFT_WORDS = (LINE_LOCAL ? 4 : WIDTH >> BLOCK_LOG2)*(LEFT_HEIGHT / 8);
    localparam int TOP_BITS = $clog2(TOP_WORDS);
    localparam int LEFT_BITS = $clog2(LEFT_WORDS);
    logic [2:0] response_bank [0:7];
    logic [7:0] bank_sample [0:7];
    logic accepted, pending, response_vertical;
    logic [12:0] request_axis [0:7], write_column [0:3];

    assign request_ready = !reset && !response_valid && (!REGISTERED_REQUEST || !pending);
    assign accepted = request_valid && request_ready;
    for (genvar lane=0; lane<8; lane++) begin : lanes
        assign request_axis[lane] = request_vertical ? request_y - 13'(lane) : request_x + 13'(lane);
        assign response_samples[8*lane+:8] = bank_sample[response_bank[lane]];
    end
    for (genvar lane=0; lane<4; lane++) begin : write_lanes
        assign write_column[lane] = write_x + 13'(lane);
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            response_valid <= 0;
            pending <= 0;
        end else if (accepted) begin
            pending <= REGISTERED_REQUEST;
            response_valid <= !REGISTERED_REQUEST;
            response_vertical <= request_vertical;
            response_available <= request_mask;
            for (int lane=0; lane<8; lane++)
                response_bank[lane] <= request_axis[lane][2:0];
        end else if (REGISTERED_REQUEST && pending) begin
            pending <= 0;
            response_valid <= 1;
        end else if (response_ready)
            response_valid <= 0;
    end

    for (genvar bank=0; bank<8; bank++) begin : edge_bank
        logic [7:0] left_strip [0:LEFT_WORDS-1];
        logic write_top, write_left, read_bank;
        logic [1:0] top_lane, left_lane;
        logic [12:0] read_axis;
        logic [TOP_BITS-1:0] top_write_address, top_read_address;
        logic [LEFT_BITS-1:0] left_write_address, left_read_address;

        // Four top strips retain the preceding CTU-row bottom along with
        // both current strips. Right strips only resolve within a CTU row.
        assign top_write_address = TOP_BITS'((LINE_LOCAL ? 13'(write_y[BLOCK_LOG2+1:BLOCK_LOG2]) :
                                             13'(write_y[12:BLOCK_LOG2]))*TOP_PITCH_WORDS) +
                                   TOP_BITS'(write_column[top_lane][12:3]);
        assign left_write_address = LEFT_BITS'((LINE_LOCAL ? 13'(write_column[left_lane][BLOCK_LOG2+1:BLOCK_LOG2]) :
                                              13'(write_column[left_lane][12:BLOCK_LOG2]))*(LEFT_HEIGHT/8)) +
                                    (LINE_LOCAL ? LEFT_BITS'(write_y[BLOCK_LOG2:3]) : LEFT_BITS'(write_y[12:3]));
        assign top_read_address = TOP_BITS'((LINE_LOCAL ? 13'(request_y[BLOCK_LOG2+1:BLOCK_LOG2]) :
                                             13'(request_y[12:BLOCK_LOG2]))*TOP_PITCH_WORDS) + TOP_BITS'(read_axis[12:3]);
        assign left_read_address = LEFT_BITS'((LINE_LOCAL ? 13'(request_x[BLOCK_LOG2+1:BLOCK_LOG2]) :
                                               13'(request_x[12:BLOCK_LOG2]))*(LEFT_HEIGHT/8)) +
                                   (LINE_LOCAL ? LEFT_BITS'(read_axis[BLOCK_LOG2:3]) : LEFT_BITS'(read_axis[12:3]));

        always_comb begin
            write_top = 0;
            write_left = 0;
            read_bank = 0;
            top_lane = 0;
            left_lane = 0;
            read_axis = 0;
            for (int lane=0; lane<4; lane++) begin
                if (write_mask[lane] && (&write_y[BLOCK_LOG2-1:0]) && write_column[lane][2:0] == 3'(bank)) begin
                    write_top = 1;
                    top_lane = 2'(lane);
                end
                if (write_mask[lane] && (&write_column[lane][BLOCK_LOG2-1:0]) && write_y[2:0] == 3'(bank)) begin
                    write_left = 1;
                    left_lane = 2'(lane);
                end
            end
            for (int lane=0; lane<8; lane++) begin
                if (request_mask[lane] && request_axis[lane][2:0] == 3'(bank)) begin
                    read_bank = 1;
                    read_axis = request_axis[lane];
                end
            end
        end

        always_ff @(posedge clk) begin
            if (write_left)
                left_strip[left_write_address] <= write_data[8*left_lane+:8];
        end
        if (REGISTERED_REQUEST) begin : registered_request
            (* ram_style = "block" *) logic [7:0] top_strip [0:TOP_WORDS-1];
            logic read_this_bank;
            logic [TOP_BITS-1:0] top_address;
            logic [LEFT_BITS-1:0] left_address;
            logic [7:0] top_sample, left_sample;
            assign bank_sample[bank] = response_vertical ? left_sample : top_sample;
            always_ff @(posedge clk) begin
                if (write_top)
                    top_strip[top_write_address] <= write_data[8*top_lane+:8];
                if (accepted) begin
                    read_this_bank <= read_bank;
                    top_address <= top_read_address;
                    left_address <= left_read_address;
                end
                if (pending && read_this_bank && !response_vertical)
                    top_sample <= top_strip[top_address];
                if (pending && read_this_bank && response_vertical)
                    left_sample <= left_strip[left_address];
            end
        end else begin : direct_request
            logic [7:0] top_strip [0:TOP_WORDS-1];
            always_ff @(posedge clk) begin
                if (write_top)
                    top_strip[top_write_address] <= write_data[8*top_lane+:8];
                if (accepted && read_bank) begin
                    if (request_vertical)
                        bank_sample[bank] <= left_strip[left_read_address];
                    else
                        bank_sample[bank] <= top_strip[top_read_address];
                end
            end
        end
    end
endmodule
