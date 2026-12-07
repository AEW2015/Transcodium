`timescale 1ns/1ps

// Buffer a compressed slice and decode it into a reserved coefficient bank.
// Streaming capture lets entropy read from scratch RAM while it fills.
// Direct streaming feeds the entropy decoder on the input handshake.
module prores_buffered_coeff_slice #(
    parameter int BUFFER_BYTES = 8192,
    parameter int BANKS = 2,
    parameter bit READ_CLEAR = 0,
    parameter bit STREAM_CAPTURE = 0,
    parameter bit DIRECT_STREAM = 0,
    parameter bit TRACE_SLICE = 0,
    localparam int BANK_BITS = BANKS > 1 ? $clog2(BANKS) : 1
) (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic [BANK_BITS-1:0] start_bank,
    input logic [3:0] mb_width,
    input logic [15:0] y_bytes, cb_bytes, cr_bytes,
    input logic in_valid, in_last,
    input logic [7:0] in_data,
    output logic in_ready,
    output logic status_valid,
    input logic status_ready,
    output logic [1:0] status,
    input logic read_enable,
    input logic [BANK_BITS-1:0] read_bank,
    input logic [8:0] read_row,
    output logic [7:0][15:0] read_levels,
    output wire [287:0] slice_io_trace
);
    localparam int ADDR_BITS = $clog2(BUFFER_BYTES);
    typedef enum logic [2:0] {IDLE, CAPTURE, START, DECODE, DRAIN, RESULT} state_t;
    state_t state;
    (* ram_style = "block" *) logic [7:0] compressed [0:BUFFER_BYTES-1];
    logic [1:0][7:0] slice_head;
    logic [ADDR_BITS:0] write_cursor, read_cursor, slice_bytes;
    logic [ADDR_BITS:0] committed_cursor;
    logic [BANK_BITS-1:0] saved_bank;
    logic [3:0] saved_width;
    logic [15:0] saved_y, saved_cb, saved_cr;
    logic entropy_start_ready, entropy_in_ready, entropy_status_valid;
    logic [1:0] entropy_status;
    logic read_valid, read_last;
    logic [7:0] ram_read_byte, head_read_byte;
    logic read_from_head;
    logic spill_valid, spill_last;
    logic [7:0] spill_byte;

    wire [17:0] byte_count = 18'(y_bytes) + 18'(cb_bytes) + 18'(cr_bytes);
    wire capture_open = state == CAPTURE ||
                        (STREAM_CAPTURE && (state == START || state == DECODE || state == DRAIN));
    wire accept_byte = in_valid && in_ready;
    wire accept_tail = accept_byte && write_cursor + 1'b1 == slice_bytes;
    wire malformed_end = accept_byte && in_last != accept_tail;
    // BRAM output is the first byte slot. During backpressure, save its
    // byte while a new read can refill that slot. The BRAM
    // enable depends on registered occupancy and scratch availability.
    wire advance_read = !spill_valid || !read_valid;
    // Narrow RAM ports can share a physical word even when their byte
    // addresses differ. Publish complete aligned groups one cycle after
    // writing them. The final partial group is safe once capture finishes.
    wire complete_group = (read_cursor >> 4) < (committed_cursor >> 4);
    wire capture_complete = committed_cursor == slice_bytes;
    wire byte_available = STREAM_CAPTURE
        ? complete_group || (capture_complete && read_cursor < committed_cursor)
        : read_cursor < write_cursor;
    wire request_byte = state == DECODE && advance_read && byte_available;

    assign start_ready = state == IDLE;
    wire feed_entropy = state == DECODE && write_cursor < slice_bytes;
    assign in_ready = DIRECT_STREAM
        ? write_cursor < slice_bytes && (state == DRAIN || (feed_entropy && entropy_in_ready))
        : capture_open && write_cursor < slice_bytes;
    assign status_valid = state == RESULT;

    wire write_byte = accept_byte && state != DRAIN;
    wire [7:0] read_byte = read_from_head ? head_read_byte : ram_read_byte;
    wire entropy_take = state == DECODE && (spill_valid || read_valid) && entropy_in_ready;
    wire [7:0] entropy_byte = spill_valid ? spill_byte : read_byte;

    if (TRACE_SLICE) begin : slice_io
        function automatic logic [31:0] crc_byte(input logic [31:0] crc, input logic [7:0] data);
            logic [31:0] value;
            value = crc ^ 32'(data);
            for (int bit_index = 0; bit_index < 8; bit_index++)
                value = (value >> 1) ^ (value[0] ? 32'hedb88320 : 32'd0);
            return value;
        endfunction

        logic write_pending, read_pending;
        logic [7:0] write_data, read_data;
        logic [31:0] write_crc, read_crc;
        logic [15:0] written, consumed;
        logic [63:0] ram_prefix, entropy_prefix;
        logic [7:0] spill_saved, spill_selected;
        logic [3:0] ram_prefix_count, entropy_prefix_count;
        // Sample each registered RAM byte once, when its slot is consumed
        // directly or the byte is handed off to the spill register.
        wire ram_handoff = state == DECODE && read_valid && !spill_valid;
        // Include any byte captured on the cycle that produced the lane error.
        wire [31:0] write_result = write_pending ? crc_byte(write_crc, write_data) : write_crc;
        wire [31:0] read_result = read_pending ? crc_byte(read_crc, read_data) : read_crc;
        assign slice_io_trace = {
            8'd0, spill_selected, spill_saved, entropy_prefix_count, ram_prefix_count,
            entropy_prefix, ram_prefix, ~read_result, ~write_result, 16'd0, consumed,
            16'(read_cursor), written
        };

        always_ff @(posedge clk) begin
            if (reset || (start_valid && start_ready)) begin
                write_crc <= '1;
                read_crc <= '1;
                write_pending <= 0;
                read_pending <= 0;
                written <= 0;
                consumed <= 0;
                ram_prefix <= '0;
                entropy_prefix <= '0;
                spill_saved <= '0;
                spill_selected <= '0;
                ram_prefix_count <= 0;
                entropy_prefix_count <= 0;
            end else begin
                write_pending <= write_byte;
                read_pending <= entropy_take;
                write_crc <= write_result;
                read_crc <= read_result;
                if (write_byte) begin
                    write_data <= in_data;
                    written <= written + 1'b1;
                end
                if (ram_handoff && ram_prefix_count < 8) begin
                    ram_prefix[8*ram_prefix_count[2:0]+:8] <= read_byte;
                    spill_saved[ram_prefix_count[2:0]] <= !entropy_in_ready;
                    ram_prefix_count <= ram_prefix_count + 1'b1;
                end
                if (entropy_take && entropy_prefix_count < 8) begin
                    entropy_prefix[8*entropy_prefix_count[2:0]+:8] <= entropy_byte;
                    spill_selected[entropy_prefix_count[2:0]] <= spill_valid;
                    entropy_prefix_count <= entropy_prefix_count + 1'b1;
                end
                if (entropy_take) begin
                    read_data <= entropy_byte;
                    consumed <= consumed + 1'b1;
                end
            end
        end
    end else begin : no_slice_io
        assign slice_io_trace = '0;
    end

    always_ff @(posedge clk) begin
        if (start_valid && start_ready)
            committed_cursor <= 0;
        else
            committed_cursor <= write_cursor;
        // Capture the slice prefix in registers. The first two byte
        // addresses returned the previous slice on the Avant EBR mapping.
        if (write_byte) begin
            if (write_cursor < 2)
                slice_head[write_cursor[0]] <= in_data;
            else
                compressed[write_cursor[ADDR_BITS-1:0]] <= in_data;
        end
        if (request_byte) begin
            read_from_head <= read_cursor < 2;
            if (read_cursor < 2)
                head_read_byte <= slice_head[read_cursor[0]];
            else
                ram_read_byte <= compressed[read_cursor[ADDR_BITS-1:0]];
        end
    end

    prores_slice_coefficients #(.BANKS(BANKS), .READ_CLEAR(READ_CLEAR)) coefficients (
        .clk, .reset, .abort_write(malformed_end),
        .start_valid(state == START), .start_ready(entropy_start_ready),
        .start_bank(saved_bank), .mb_width(saved_width),
        .y_bytes(saved_y), .cb_bytes(saved_cb), .cr_bytes(saved_cr),
        .in_valid(DIRECT_STREAM ? feed_entropy && in_valid : state == DECODE && (spill_valid || read_valid)),
        .in_last(DIRECT_STREAM ? in_last : (spill_valid ? spill_last : read_last)),
        .in_data(DIRECT_STREAM ? in_data : entropy_byte),
        .in_ready(entropy_in_ready),
        .status_valid(entropy_status_valid), .status_ready(1'b1), .status(entropy_status),
        .read_enable, .read_bank, .read_row, .read_levels
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            read_valid <= 0;
            spill_valid <= 0;
        end else if (malformed_end) begin
            read_valid <= 0;
            spill_valid <= 0;
            status <= 2;
            state <= RESULT;
        end else begin
            if (accept_byte)
                write_cursor <= write_cursor + 1'b1;
            case (state)
                IDLE: if (start_valid) begin
                    saved_bank <= start_bank;
                    saved_width <= mb_width;
                    saved_y <= y_bytes;
                    saved_cb <= cb_bytes;
                    saved_cr <= cr_bytes;
                    slice_bytes <= (ADDR_BITS+1)'(byte_count);
                    write_cursor <= 0;
                    if (byte_count == 0 || byte_count > 18'(BUFFER_BYTES)) begin
                        status <= 2;
                        state <= RESULT;
                    end else
                        state <= (STREAM_CAPTURE || DIRECT_STREAM) ? START : CAPTURE;
                end
                CAPTURE: if (accept_tail)
                    state <= START;
                START: if (entropy_start_ready) begin
                    read_cursor <= 0;
                    read_valid <= 0;
                    spill_valid <= 0;
                    state <= DECODE;
                end
                DECODE: begin
                    if (spill_valid) begin
                        if (entropy_in_ready)
                            spill_valid <= 0;
                    end else if (read_valid && !entropy_in_ready) begin
                        spill_valid <= 1;
                        spill_byte <= read_byte;
                        spill_last <= read_last;
                    end
                    if (advance_read) begin
                        read_valid <= request_byte;
                        if (request_byte) begin
                            read_cursor <= read_cursor + 1'b1;
                            read_last <= read_cursor + 1'b1 == slice_bytes;
                        end
                    end
                    if (entropy_status_valid) begin
                        read_valid <= 0;
                        spill_valid <= 0;
                        status <= entropy_status;
                        state <= write_cursor == slice_bytes || accept_tail ? RESULT : DRAIN;
                    end
                end
                DRAIN: if (accept_tail)
                    state <= RESULT;
                RESULT: if (status_ready)
                    state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
