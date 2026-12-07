`timescale 1ns/1ps

// Private single-outstanding receiver fed by the existing TX and fence FSM.
// Host buffers are 32-byte aligned and owned through the rounded-up length.
module pcie_packet_dma_rx128 #(
    parameter integer MAX_RX_REQUEST = 128
) (
    input logic clk, rst,
    input logic command_valid, command_to_host,
    output logic command_ready,
    input logic [63:0] command_address,
    input logic [31:0] command_bytes,
    output logic result_valid,
    input logic result_ready,
    output logic result_error,
    output logic [31:0] transferred_bytes,

    input logic write_valid,
    output logic write_ready,
    input logic [255:0] write_data,
    input logic [31:0] write_keep,
    input logic write_last,
    output logic read_valid,
    input logic read_ready,
    output logic [255:0] read_data,
    output logic [31:0] read_keep,
    output logic read_last,

    output logic [255:0] rq_data,
    output logic [61:0] rq_user,
    output logic [7:0] rq_keep,
    output logic rq_valid, rq_last,
    input logic rq_ready,
    input logic [255:0] rc_data,
    input logic [42:0] rc_user,
    input logic rc_valid,
    output logic rc_pending,
    output logic telemetry_rx_rq_valid, telemetry_rx_rc_beat, telemetry_rx_rc_terminal
);
    typedef enum logic [3:0] {
        IDLE, READ_REQUEST, READ_WAIT,
        CAPTURE_WRITE, WRITE_HEAD, WRITE_TAIL, FENCE, FENCE_REPLY, COMPLETE
    } phase_t;
    phase_t phase;
    logic [63:0] address;
    logic [31:0] remaining;
    logic [255:0] payload;
    logic rx_ready, rx_pending, rx_out_valid, rx_done, rx_error;
    localparam int RECEIVE_BYTES = MAX_RX_REQUEST > 128 ? MAX_RX_REQUEST : 128;
    localparam int LENGTH_BITS = $clog2(RECEIVE_BYTES + 1);
    localparam int ALIGN_BITS = $clog2(RECEIVE_BYTES);
    typedef logic [LENGTH_BITS-1:0] length_t;
    length_t rx_length, rx_logical_length;
    wire [31:0] byte_count = remaining > 32 ? 32 : remaining;
    wire [31:0] expected_keep = remaining > 31 ? '1 : (32'd1 << remaining[4:0]) - 1;
    wire request_fire = rq_valid && rq_ready;
    wire [64:0] last_block = {1'b0, command_address} +
                             (({33'b0, command_bytes} - 65'd1) & ~65'd31);
    wire head_good = rc_user[32] && !rc_user[33] && !rc_user[42] &&
                     rc_data[15:12] == 0 && rc_data[45:43] == 0 &&
                     rc_data[11:0] == address[11:0] &&
                     rc_data[30];
    wire fence_good = head_good && rc_user[34] && rc_data[42:32] == 11'd1 &&
                      rc_user[37:35] == 3'd3 && rc_user[31:0] == 32'h0000f000 &&
                      rc_data[127:96] == payload[31:0];

    assign command_ready = phase == IDLE && !rst;
    assign write_ready = phase == CAPTURE_WRITE && !rst;
    assign read_valid = phase == READ_WAIT && rx_out_valid && !rst;
    assign read_last = remaining <= 32;
    assign result_valid = phase == COMPLETE && !rst;
    assign rc_pending = rx_pending || phase == FENCE_REPLY;
    assign telemetry_rx_rq_valid = !rst && phase == READ_REQUEST && rq_valid;
    assign telemetry_rx_rc_beat = !rst && phase == READ_WAIT && rx_pending && rc_valid;

    // Request alignment divides the 4 KiB PCIe boundary.
    always_comb begin
        rx_length = length_t'(RECEIVE_BYTES) - length_t'(address[ALIGN_BITS-1:0]);
        if (rx_length > MAX_RX_REQUEST) rx_length = length_t'(MAX_RX_REQUEST);
        rx_logical_length = rx_length;
        if (remaining < 32'(rx_length)) begin
            rx_logical_length = length_t'(remaining);
            rx_length = (rx_logical_length + 31) & ~length_t'(31);
        end
    end

    if (MAX_RX_REQUEST != 32 && MAX_RX_REQUEST != 128 && MAX_RX_REQUEST != 256) begin : unsupported_cap
        initial $fatal(1, "MAX_RX_REQUEST must be 32, 128 or 256");
    end
    packet_dma_read_rc #(.MAX_RX_REQUEST(RECEIVE_BYTES)) receiver (
        .clk, .reset(rst), .request_start(phase == READ_REQUEST && request_fire),
        .request_ready(rx_ready), .request_low_address(address[11:0]),
        .request_padded_bytes(rx_length), .request_logical_bytes(rx_logical_length),
        .rc_valid(rc_valid && phase == READ_WAIT), .rc_data, .rc_user, .rc_pending(rx_pending),
        .out_valid(rx_out_valid), .out_last(), .out_ready(read_ready && phase == READ_WAIT),
        .out_data(read_data), .out_keep(read_keep), .result_valid(rx_done),
        .result_error(rx_error), .result_ready(phase == READ_WAIT),
        .telemetry_rc_terminal(telemetry_rx_rc_terminal)
    );

    always_comb begin
        rq_data = 0;
        rq_user = 0;
        rq_keep = 8'h0f;
        rq_valid = (phase == READ_REQUEST && rx_ready) || phase == FENCE ||
                   phase == WRITE_HEAD || phase == WRITE_TAIL;
        rq_last = phase != WRITE_HEAD;
        if (phase == WRITE_TAIL) begin
            rq_data[127:0] = payload[255:128];
        end else begin
            rq_data[63:2] = address[63:2];
            rq_data[74:64] = phase == FENCE ? 11'd1 : 11'd8;
            if (phase == READ_REQUEST) rq_data[74:64] = 11'(rx_length >> 2);
            rq_user[7:0] = phase == FENCE ? 8'h0f : 8'hff;
            if (phase == WRITE_HEAD) begin
                rq_data[78:75] = 4'd1;
                rq_data[255:128] = payload[127:0];
                rq_keep = 8'hff;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
            transferred_bytes <= 0;
            result_error <= 0;
        end else begin
            case (phase)
                IDLE: if (command_valid && command_ready) begin
                    transferred_bytes <= 0;
                    result_error <= 0;
                    address <= command_address;
                    remaining <= command_bytes;
                    if (command_bytes == 0 || command_address[4:0] != 0 || last_block[64]) begin
                        phase <= COMPLETE;
                        result_error <= 1;
                    end else if (command_to_host) phase <= CAPTURE_WRITE;
                    else phase <= READ_REQUEST;
                end
                READ_REQUEST: if (request_fire) phase <= READ_WAIT;
                READ_WAIT: begin
                    if (read_valid && read_ready) begin
                        transferred_bytes <= transferred_bytes + byte_count;
                        remaining <= remaining - byte_count;
                        if (remaining > 32) address <= address + 32;
                    end
                    if (rx_done) begin
                        if (rx_error) result_error <= 1;
                        phase <= rx_error || remaining == 0 ? COMPLETE : READ_REQUEST;
                    end
                end
                CAPTURE_WRITE: if (write_valid && write_ready) begin
                    if (write_keep != expected_keep || write_last != (remaining <= 32)) begin
                        result_error <= 1;
                        if (transferred_bytes == 0) phase <= COMPLETE;
                        else begin
                            address <= address - 32;
                            phase <= FENCE;
                        end
                    end else begin
                        for (int b=0; b<32; ++b)
                            payload[8*b +: 8] <= write_keep[b] ? write_data[8*b +: 8] : 8'd0;
                        phase <= WRITE_HEAD;
                    end
                end
                WRITE_HEAD: if (request_fire) phase <= WRITE_TAIL;
                WRITE_TAIL: if (request_fire) begin
                    transferred_bytes <= transferred_bytes + byte_count;
                    if (remaining <= 32) phase <= FENCE;
                    else begin
                        remaining <= remaining - 32;
                        address <= address + 32;
                        phase <= CAPTURE_WRITE;
                    end
                end
                FENCE: if (request_fire) phase <= FENCE_REPLY;
                FENCE_REPLY: if (rc_valid && (rc_user[34] || rc_user[38])) begin
                    if (!fence_good) result_error <= 1;
                    phase <= COMPLETE;
                end
                COMPLETE: if (result_ready) phase <= IDLE;
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
