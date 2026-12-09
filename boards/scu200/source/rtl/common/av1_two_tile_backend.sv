`timescale 1ns/1ps

// Own two independently coded tiles until their complete OBU retires.
module av1_two_tile_backend #(
    parameter int CONTEXT_ADDRESS_WIDTH = 10,
    parameter int TILE_ADDRESS_WIDTH = 17,
    parameter bit PACKED_ULTRARAM = 1
) (
    input logic clk, reset,
    input logic [1:0] load_valid,
    output logic [1:0] load_ready,
    input logic [1:0][CONTEXT_ADDRESS_WIDTH-1:0] load_address,
    input logic [1:0][255:0] load_cdf,
    input logic start_valid,
    output logic start_ready,
    input logic [7:0] header_bytes,
    input logic [2:0] tile_size_bytes,
    input logic [1:0] in_valid,
    output logic [1:0] in_ready,
    input logic [1:0][CONTEXT_ADDRESS_WIDTH-1:0] in_address,
    input logic [1:0][3:0] in_symbol, in_max_symbol,
    input logic [1:0] adapt,
    input logic [1:0] finish,
    output logic [1:0] finish_ready,
    input logic header_valid,
    output logic header_ready,
    input logic [7:0] header_data,
    output logic byte_valid, byte_last,
    output logic [7:0] byte_data,
    input logic byte_ready,
    output logic frame_error
);
    typedef enum logic [1:0] {IDLE, CODING, DRAINING, FAILED} state_t;
    state_t state;
    logic [1:0] lane_load_ready, lane_in_ready, lane_finish_ready, tile_done, tile_error;
    logic [1:0][TILE_ADDRESS_WIDTH:0] tile_bytes;
    logic [TILE_ADDRESS_WIDTH-1:0] tile_address;
    logic [1:0][7:0] tile_data;
    logic [7:0] frame_header_bytes;
    logic [2:0] frame_tile_size_bytes;
    logic submit_ready, reject;
    wire start = start_valid && start_ready;
    wire coding = state == CODING;
    wire idle = state == IDLE && !reset;
    wire send_frame = coding && (&tile_done) && !(|tile_error);

    assign load_ready = idle ? lane_load_ready : '0;
    assign start_ready = idle && !(|load_valid);
    assign in_ready = coding ? lane_in_ready : '0;
    assign finish_ready = coding ? lane_finish_ready : '0;

    for (genvar lane = 0; lane < 2; ++lane) begin : tiles
        av1_adaptive_tile #(
            .CONTEXT_ADDRESS_WIDTH(CONTEXT_ADDRESS_WIDTH),
            .BYTE_ADDRESS_WIDTH(TILE_ADDRESS_WIDTH), .PACKED_ULTRARAM(PACKED_ULTRARAM)
        ) tile (
            .clk, .reset(reset || state == FAILED),
            .load_valid(load_valid[lane] && load_ready[lane]), .load_ready(lane_load_ready[lane]),
            .load_address(load_address[lane]), .load_cdf(load_cdf[lane]), .start,
            .in_valid(in_valid[lane] && in_ready[lane]), .in_ready(lane_in_ready[lane]),
            .in_address(in_address[lane]), .in_symbol(in_symbol[lane]),
            .in_max_symbol(in_max_symbol[lane]), .adapt(adapt[lane]),
            .finish(finish[lane] && finish_ready[lane]), .finish_ready(lane_finish_ready[lane]),
            .done(tile_done[lane]), .error(tile_error[lane]),
            .read_address(tile_address), .read_data(tile_data[lane]), .size(tile_bytes[lane])
        );
    end

    av1_frame_packet #(.TILE_ADDRESS_WIDTH(TILE_ADDRESS_WIDTH)) packet (
        .clk, .reset, .submit_valid(send_frame), .submit_ready,
        .header_bytes(frame_header_bytes), .tile_size_bytes(frame_tile_size_bytes), .tile_bytes,
        .header_valid, .header_ready, .header_data, .tile_address, .tile_data,
        .byte_valid, .byte_last, .byte_data, .byte_ready, .reject
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            frame_error <= 0;
        end else case (state)
            IDLE: if (start) begin
                frame_header_bytes <= header_bytes;
                frame_tile_size_bytes <= tile_size_bytes;
                frame_error <= 0;
                state <= CODING;
            end
            CODING: if (|tile_error) begin
                frame_error <= 1;
                state <= FAILED;
            end else if (send_frame && submit_ready) state <= DRAINING;
            DRAINING: if (reject) begin
                frame_error <= 1;
                state <= FAILED;
            end else if (byte_last && byte_ready) state <= IDLE;
            FAILED: state <= IDLE;
            default: state <= IDLE;
        endcase
    end
endmodule
