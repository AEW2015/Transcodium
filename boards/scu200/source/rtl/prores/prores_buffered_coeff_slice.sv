`timescale 1ns/1ps

// Buffer a compressed slice and decode it into a reserved coefficient bank.
// Streaming capture lets entropy read each byte as it arrives in scratch RAM.
module prores_buffered_coeff_slice #(
    parameter int BUFFER_BYTES = 8192,
    parameter int BANKS = 2,
    parameter bit READ_CLEAR = 0,
    parameter bit STREAM_CAPTURE = 0,
    parameter bit WIDE_INPUT = 0,
    parameter bit RETIME_WORD_DECODER = 0,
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
    input logic in_pair,
    input logic [7:0] in_second,
    output logic status_valid,
    input logic status_ready,
    output logic [1:0] status,
    input logic read_enable,
    input logic [BANK_BITS-1:0] read_bank,
    input logic [8:0] read_row,
    output logic [7:0][15:0] read_levels
);
    localparam int ADDR_BITS = $clog2(BUFFER_BYTES);
    typedef enum logic [2:0] {IDLE, CAPTURE, START, DECODE, DRAIN, RESULT} state_t;
    state_t state;
    logic [ADDR_BITS:0] write_cursor, read_cursor, slice_bytes;
    logic [BANK_BITS-1:0] saved_bank;
    logic [3:0] saved_width;
    logic [15:0] saved_y, saved_cb, saved_cr;
    logic entropy_start_ready, entropy_in_ready, entropy_status_valid;
    logic [1:0] entropy_status;
    logic read_valid, read_last;
    logic [7:0] read_byte;
    logic spill_valid, spill_last;
    logic [7:0] spill_byte;

    wire [17:0] byte_count = 18'(y_bytes) + 18'(cb_bytes) + 18'(cr_bytes);
    wire capture_open = state == CAPTURE ||
                        (STREAM_CAPTURE && (state == START || state == DECODE || state == DRAIN));
    wire accept_byte = in_valid && in_ready;
    wire take_pair = WIDE_INPUT && in_pair;
    wire [ADDR_BITS:0] write_next = write_cursor + (ADDR_BITS+1)'(take_pair ? 2'd2 : 2'd1);
    wire accept_tail = accept_byte && write_next == slice_bytes;
    wire malformed_end = accept_byte && (in_last != accept_tail || write_next > slice_bytes);
    // BRAM output is the first byte slot. During backpressure, save its
    // byte while a new read can refill that slot. The BRAM
    // enable depends on registered occupancy and scratch availability.
    wire advance_read = !spill_valid || !read_valid;
    wire request_byte = state == DECODE && advance_read && read_cursor < write_cursor;

    assign start_ready = state == IDLE;
    assign in_ready = capture_open && write_cursor < slice_bytes;
    assign status_valid = state == RESULT;

    if (WIDE_INPUT) begin : byte_banks
        logic read_bank_select;
        logic [1:0][7:0] read_bank_byte;
        wire [ADDR_BITS-1:0] first_address = write_cursor[ADDR_BITS-1:0];
        wire [ADDR_BITS-1:0] second_address = first_address + 1'b1;
        wire write_enable = accept_byte && !malformed_end && state != DRAIN;
        assign read_byte = read_bank_byte[read_bank_select];
        always_ff @(posedge clk)
            if (request_byte) read_bank_select <= read_cursor[0];

        for (genvar bank = 0; bank < 2; bank++) begin : banks
            (* ram_style = "block" *) logic [7:0] compressed [0:(BUFFER_BYTES+1)/2-1];
            wire first_bank = first_address[0] == bank[0];
            wire [ADDR_BITS-2:0] address = first_bank ? first_address[ADDR_BITS-1:1] :
                                                                   second_address[ADDR_BITS-1:1];
            wire [7:0] value = first_bank ? in_data : in_second;
            always_ff @(posedge clk) begin
                if (write_enable && (first_bank || take_pair)) compressed[address] <= value;
                if (request_byte) read_bank_byte[bank] <= compressed[read_cursor[ADDR_BITS-1:1]];
            end
        end
    end else begin : byte_memory
        (* ram_style = "block" *) logic [7:0] compressed [0:BUFFER_BYTES-1];
        always_ff @(posedge clk) begin
            if (accept_byte && state != DRAIN)
                compressed[write_cursor[ADDR_BITS-1:0]] <= in_data;
            if (request_byte)
                read_byte <= compressed[read_cursor[ADDR_BITS-1:0]];
        end
    end

    prores_slice_coefficients #(.BANKS(BANKS), .READ_CLEAR(READ_CLEAR),
        .RETIME_WORD_DECODER(RETIME_WORD_DECODER)) coefficients (
        .clk, .reset, .abort_write(malformed_end),
        .start_valid(state == START), .start_ready(entropy_start_ready),
        .start_bank(saved_bank), .mb_width(saved_width),
        .y_bytes(saved_y), .cb_bytes(saved_cb), .cr_bytes(saved_cr),
        .in_valid(state == DECODE && (spill_valid || read_valid)),
        .in_last(spill_valid ? spill_last : read_last),
        .in_data(spill_valid ? spill_byte : read_byte),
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
                write_cursor <= write_next;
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
                        state <= STREAM_CAPTURE ? START : CAPTURE;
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
