`timescale 1ns/1ps
// One PCIE4CE requester serves both queued packet directions. The caller
// enables admission and owns outstanding RQ/RC across function recovery.
module queued_packet_requester #(
    parameter int MAX_RX_REQUEST = 128,
    parameter int READ_WINDOW = 1
) (
    input logic clk, rst, stop_admission,
    output logic requester_idle, rc_pending,

    input logic rx_request_valid, rx_request_slot,
    output logic rx_request_ready,
    input logic [63:0] rx_request_address,
    input logic [31:0] rx_request_bytes,
    output logic rx_beat_valid, rx_beat_last,
    input logic rx_beat_ready,
    output logic [255:0] rx_beat_data,
    output logic [31:0] rx_beat_keep,
    output logic rx_done_valid, rx_done_slot,
    input logic rx_done_ready,
    output logic [7:0] rx_status,
    output logic [31:0] rx_transferred_bytes,

    input logic tx_request_valid, tx_request_slot,
    output logic tx_request_ready,
    input logic [63:0] tx_request_address,
    input logic [31:0] tx_request_bytes,
    input logic tx_beat_valid, tx_beat_last, tx_store_failed,
    output logic tx_beat_ready,
    input logic [255:0] tx_beat_data,
    input logic [31:0] tx_beat_keep,
    output logic tx_fence_valid, tx_fence_slot,
    input logic tx_fence_ready,
    output logic [7:0] tx_fence_status,
    output logic [31:0] tx_transferred_bytes,

    output logic [255:0] rq_data,
    output logic [61:0] rq_user,
    output logic [7:0] rq_keep,
    output logic rq_valid, rq_last,
    input logic rq_ready,
    input logic [255:0] rc_data,
    input logic [42:0] rc_user,
    input logic rc_valid,
    output logic telemetry_rx_rq_valid, telemetry_rx_rc_beat, telemetry_rx_rc_terminal
);
    localparam logic [7:0] RX_ERROR = 8'd2;
    localparam logic [7:0] TX_ERROR = 8'd5;
    logic active_slot, active_tx, command_pending;
    logic [63:0] active_address;
    logic dma_ready, dma_done, dma_error, dma_read_valid, dma_write_ready;
    logic [31:0] transferred_bytes, expected_bytes;
    wire accept_command = !stop_admission && !command_pending && dma_ready;
    wire choose_tx = tx_request_valid;
    wire retire_ready = active_tx ? tx_fence_ready : rx_done_ready;
    wire length_error = transferred_bytes != expected_bytes;

    // Service host egress first so an old descriptor can release its slot.
    assign rx_request_ready = accept_command && !choose_tx;
    assign tx_request_ready = accept_command;
    assign requester_idle = dma_ready && !command_pending;

    assign rx_beat_valid = dma_read_valid && !active_tx;
    assign rx_done_valid = dma_done && !active_tx;
    assign rx_done_slot = active_slot;
    assign rx_status = dma_error || length_error ? RX_ERROR : 8'd0;
    assign rx_transferred_bytes = transferred_bytes;

    assign tx_beat_ready = active_tx && dma_write_ready && !tx_store_failed;
    assign tx_fence_valid = dma_done && active_tx;
    assign tx_fence_slot = active_slot;
    assign tx_fence_status = dma_error || length_error ? TX_ERROR : 8'd0;
    assign tx_transferred_bytes = transferred_bytes;

    always_ff @(posedge clk) begin
        if (rst) begin
            active_slot <= 0;
            active_tx <= 0;
            command_pending <= 0;
            expected_bytes <= 0;
        end else if (accept_command && (rx_request_valid || tx_request_valid)) begin
            command_pending <= 1;
            active_slot <= choose_tx ? tx_request_slot : rx_request_slot;
            active_tx <= choose_tx;
            active_address <= choose_tx ? tx_request_address : rx_request_address;
            expected_bytes <= choose_tx ? tx_request_bytes : rx_request_bytes;
        end else if (command_pending && dma_ready)
            command_pending <= 0;
    end

    // A read failure in the compressed DDR store may follow prior posted
    // host writes. An empty keep beat invokes the existing DMA engine's
    // error path, including its fence if any host payload was issued.
    pcie_packet_dma_rx128 #(.MAX_RX_REQUEST(MAX_RX_REQUEST), .READ_WINDOW(READ_WINDOW)) dma (
        .clk, .rst, .command_valid(command_pending), .command_to_host(active_tx), .command_ready(dma_ready),
        .command_address(active_address), .command_bytes(expected_bytes),
        .result_valid(dma_done), .result_ready(retire_ready), .result_error(dma_error), .transferred_bytes,
        .write_valid(active_tx && (tx_beat_valid || tx_store_failed)), .write_ready(dma_write_ready),
        .write_data(tx_beat_data), .write_keep(tx_store_failed ? 32'd0 : tx_beat_keep),
        .write_last(tx_store_failed || tx_beat_last),
        .read_valid(dma_read_valid), .read_ready(!active_tx && rx_beat_ready),
        .read_data(rx_beat_data), .read_keep(rx_beat_keep), .read_last(rx_beat_last),
        .rq_data, .rq_user, .rq_keep, .rq_valid, .rq_last, .rq_ready, .rc_data, .rc_user, .rc_valid, .rc_pending,
        .telemetry_rx_rq_valid, .telemetry_rx_rc_beat, .telemetry_rx_rc_terminal
    );
endmodule
