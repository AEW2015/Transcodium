`timescale 1ns/1ps

// Host packet DMA with ordered reads and a posted-write readback fence.
// Host buffers are 32-byte aligned and owned through the rounded-up length.
module pcie_packet_dma_rx128 #(
    parameter integer MAX_RX_REQUEST = 128,
    parameter integer READ_WINDOW = 1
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
    logic rx_issue_valid, rx_packet_last;
    logic [63:0] rx_issue_address;
    logic [10:0] rx_issue_dwords;
    logic [7:0] rx_issue_tag;
    localparam logic [7:0] FENCE_TAG = 8'h1f;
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
                      rc_data[127:96] == payload[31:0] &&
                      (READ_WINDOW == 1 || rc_data[71:64] == FENCE_TAG);

    assign command_ready = phase == IDLE && !rst;
    assign write_ready = phase == CAPTURE_WRITE && !rst;
    assign read_valid = phase == READ_WAIT && rx_out_valid && !rst;
    assign read_last = rx_packet_last;
    assign result_valid = phase == COMPLETE && !rst;
    assign rc_pending = rx_pending || phase == FENCE_REPLY;
    assign telemetry_rx_rq_valid = !rst && rx_issue_valid;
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
    if (READ_WINDOW == 1) begin : single_read
        assign rx_issue_valid = phase == READ_REQUEST && rx_ready;
        assign rx_issue_address = address;
        assign rx_issue_dwords = 11'(rx_length >> 2);
        assign rx_issue_tag = 0;
        assign rx_packet_last = remaining <= 32;
        packet_dma_read_rc #(.MAX_RX_REQUEST(RECEIVE_BYTES)) receiver (
            .clk, .reset(rst), .request_start(phase == READ_REQUEST && request_fire),
            .request_ready(rx_ready), .request_low_address(address[11:0]),
            .request_padded_bytes(rx_length), .request_logical_bytes(rx_logical_length),
            .rc_valid(rc_valid && phase == READ_WAIT), .rc_half(1'b0),
            .rc_data, .rc_user, .rc_pending(rx_pending),
            .out_valid(rx_out_valid), .out_last(), .out_ready(read_ready && phase == READ_WAIT),
            .out_data(read_data), .out_keep(read_keep), .result_valid(rx_done),
            .result_error(rx_error), .result_ready(phase == READ_WAIT),
            .telemetry_rc_terminal(telemetry_rx_rc_terminal)
        );
    end else begin : tagged_reads
        logic [7:0] request_length;
        logic completion_valid;
        logic [255:0] completion_data;
        logic [42:0] completion_user;
        if (MAX_RX_REQUEST != 128) begin : invalid_tagged_cap
            initial $fatal(1, "tagged packet reads require a 128-byte request cap");
        end
        // Isolate the hard endpoint from the per-tag completion enables.
        always_ff @(posedge clk) begin
            completion_valid <= !rst && rc_valid && phase == READ_WAIT;
            completion_data <= rc_data;
            completion_user <= rc_user;
        end
        assign rx_issue_dwords = {5'd0, request_length[7:2]};
        packet_dma_read_window #(.REQUESTS(READ_WINDOW)) receiver (
            .clk, .reset(rst), .start(phase == READ_REQUEST),
            .start_address(address), .start_bytes(remaining), .done(rx_done), .error(rx_error),
            .issue_valid(rx_issue_valid), .issue_ready(rq_ready && phase == READ_WAIT),
            .issue_address(rx_issue_address), .issue_length(request_length), .issue_tag(rx_issue_tag),
            .rc_valid(completion_valid), .rc_data(completion_data), .rc_user(completion_user),
            .rc_pending(rx_pending), .rc_terminal(telemetry_rx_rc_terminal),
            .out_valid(rx_out_valid), .out_ready(read_ready && phase == READ_WAIT), .out_last(rx_packet_last),
            .out_data(read_data), .out_keep(read_keep)
        );
    end

    always_comb begin
        rq_data = 0;
        rq_user = 0;
        rq_keep = 8'h0f;
        rq_valid = rx_issue_valid || phase == FENCE ||
                   phase == WRITE_HEAD || phase == WRITE_TAIL;
        rq_last = phase != WRITE_HEAD;
        if (phase == WRITE_TAIL) begin
            rq_data[127:0] = payload[255:128];
        end else begin
            rq_data[63:2] = address[63:2];
            rq_data[74:64] = phase == FENCE ? 11'd1 : 11'd8;
            if (rx_issue_valid) begin
                rq_data[63:2] = rx_issue_address[63:2];
                rq_data[74:64] = rx_issue_dwords;
                rq_data[103:96] = rx_issue_tag;
            end else if (phase == FENCE && READ_WINDOW > 1) rq_data[103:96] = FENCE_TAG;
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
                READ_REQUEST: if (READ_WINDOW > 1 || request_fire) phase <= READ_WAIT;
                READ_WAIT: begin
                    if (read_valid && read_ready) begin
                        transferred_bytes <= transferred_bytes + byte_count;
                        remaining <= remaining - byte_count;
                        if (remaining > 32) address <= address + 32;
                    end
                    if (rx_done) begin
                        if (rx_error) result_error <= 1;
                        phase <= READ_WINDOW > 1 || rx_error || remaining == 0 ? COMPLETE : READ_REQUEST;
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
