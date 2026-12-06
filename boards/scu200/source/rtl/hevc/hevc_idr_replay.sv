`timescale 1ns/1ps

// Synchronous packet memory and one held replay byte. Capture and replay
// are mutually exclusive in the enclosing access-unit state machine.
module hevc_idr_replay #(
    parameter int CAPACITY = 196608,
    localparam int ADDRESS_BITS = $clog2(CAPACITY),
    localparam int COUNT_BITS = $clog2(CAPACITY+1)
) (
    input logic clk, reset,
    input logic capture_valid,
    input logic [ADDRESS_BITS-1:0] capture_index,
    input logic [7:0] capture_data,
    input logic replay_enable,
    input logic [COUNT_BITS-1:0] packet_bytes,
    output logic replay_valid,
    input logic replay_ready,
    output logic [7:0] replay_data,
    output logic replay_last
);
    (* ram_style = "block" *) logic [7:0] packet [0:CAPACITY-1];
    logic [COUNT_BITS-1:0] fetch_index;
    logic held_valid, held_last;
    wire consume = replay_valid && replay_ready;
    wire prefetch = !reset && replay_enable && (!held_valid || consume) && fetch_index < packet_bytes;

    assign replay_valid = !reset && replay_enable && held_valid;
    assign replay_last = replay_valid && held_last;

    // Keep reset off the RAM read register for simple dual-port inference.
    always_ff @(posedge clk) begin
        if (!reset && capture_valid) packet[capture_index] <= capture_data;
        if (prefetch) replay_data <= packet[fetch_index[ADDRESS_BITS-1:0]];
    end

    always_ff @(posedge clk) begin
        if (reset || !replay_enable) begin
            fetch_index <= 0;
            held_valid <= 0;
            held_last <= 0;
        end else if (prefetch) begin
            fetch_index <= fetch_index+1'b1;
            held_valid <= 1;
            held_last <= fetch_index+1'b1 == packet_bytes;
        end else if (consume) begin
            held_valid <= 0;
        end
    end
endmodule
