`timescale 1ns/1ps

// Write one complete 4:2:2 slice into an owned bank. An independent reader
// may request rows from a different owned bank while coefficients are decoded.
module prores_slice_coefficients #(
    parameter int BANKS = 2,
    parameter bit READ_CLEAR = 0,
    parameter bit RETIME_WORD_DECODER = 0,
    localparam int BANK_BITS = BANKS > 1 ? $clog2(BANKS) : 1
) (
    input logic clk, reset, abort_write,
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
    output logic [7:0][15:0] read_levels
);
    typedef enum logic [2:0] {IDLE, SCRUB, CLEAR, START_PLANE, DECODE, RESULT} state_t;
    state_t state;
    logic [BANK_BITS-1:0] bank;
    logic [1:0] plane;
    logic [2:0] luma_shift;
    logic [9:0] luma_rows, chroma_rows, total_rows;
    logic [8:0] clear_row;
    logic [15:0] remaining, cb_length, cr_length;
    logic frame_error;
    logic entropy_start_ready, entropy_in_ready, entropy_status_valid, coeff_valid;
    logic [1:0] entropy_status;
    logic [4:0] coeff_block;
    logic [5:0] coeff_index;
    logic [15:0] coeff_value;
    logic [BANK_BITS+8:0] scrub_address;
    logic [BANKS-1:0] clean;
    logic [BANKS-1:0][8:0] final_read_row;

    wire accepted = in_valid && in_ready;
    wire plane_last = remaining == 1;
    wire expected_slice_last = plane == 2 && plane_last;
    wire [9:0] plane_base = plane == 2 ? luma_rows + chroma_rows : plane == 1 ? luma_rows : 0;
    wire [8:0] coeff_row = 9'(plane_base) + {1'b0, coeff_block, coeff_index[5:3]};
    wire [BANK_BITS+8:0] clear_address = state == SCRUB ? scrub_address : {bank, clear_row};
    wire [BANK_BITS+8:0] coeff_address = {bank, coeff_row};
    wire clear_coeffs = state == CLEAR || state == SCRUB;

    assign start_ready = state == IDLE;
    assign in_ready = state == DECODE && remaining != 0 && entropy_in_ready;
    assign status_valid = state == RESULT;

    prores_dc_ac_shared #(.RETIME_WORD_DECODER(RETIME_WORD_DECODER)) entropy (
        .clk, .reset(reset || abort_write), .start_valid(state == START_PLANE), .start_ready(entropy_start_ready),
        .log2_blocks(plane == 0 ? luma_shift : luma_shift-3'd1),
        .in_valid(state == DECODE && remaining != 0 && in_valid), .in_ready(entropy_in_ready),
        .in_last(plane_last || in_last), .in_data, .coeff_valid, .coeff_ready(1'b1),
        .coeff_block, .coeff_index, .coeff_value, .status_valid(entropy_status_valid),
        .status_ready(1'b1), .status(entropy_status)
    );

    for (genvar column = 0; column < 8; column++) begin : coefficient_columns
        (* ram_style = "block" *) logic [15:0] rows [0:BANKS*512-1];
        wire store_coeff = state == DECODE && coeff_valid && coeff_index[2:0] == 3'(column);
        // With read-and-clear, port B returns the old row then writes zero.
        // The scheduler owns both addresses and prevents same-bank collisions.
        always @(posedge clk) begin
            if (clear_coeffs || store_coeff)
                rows[store_coeff ? coeff_address : clear_address] <= store_coeff ? coeff_value : 16'd0;
        end
        always @(posedge clk) begin
            if (read_enable && !reset) begin
                read_levels[column] <= rows[{read_bank, read_row}];
                if (READ_CLEAR)
                    rows[{read_bank, read_row}] <= 0;
            end
        end
    end

`ifndef SYNTHESIS
    always @(posedge clk) begin
        if (READ_CLEAR && !reset && read_enable) begin
            assert (state != SCRUB);
            assert ((state != CLEAR && state != DECODE) || read_bank != bank);
        end
    end
`endif

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= READ_CLEAR ? SCRUB : IDLE;
            frame_error <= 0;
            scrub_address <= 0;
            clean <= 0;
        end else if (abort_write && state != SCRUB) begin
            state <= IDLE;
            frame_error <= 0;
        end else begin
            if (READ_CLEAR && read_enable && read_row == final_read_row[read_bank])
                clean[read_bank] <= 1;
            case (state)
                SCRUB: begin
                    scrub_address <= scrub_address + 1'b1;
                    if (scrub_address == (BANK_BITS+9)'(BANKS*512-1)) begin
                        clean <= '1;
                        state <= IDLE;
                    end
                end
                IDLE: if (start_valid) begin
                    frame_error <= 0;
                    bank <= start_bank;
                    plane <= 0;
                    clear_row <= 0;
                    remaining <= y_bytes;
                    cb_length <= cb_bytes;
                    cr_length <= cr_bytes;
                    luma_rows <= 10'(mb_width) << 5;
                    chroma_rows <= 10'(mb_width) << 4;
                    total_rows <= 10'(mb_width) << 6;
                    case (mb_width)
                        1: luma_shift <= 2;
                        2: luma_shift <= 3;
                        4: luma_shift <= 4;
                        default: luma_shift <= 5;
                    endcase
                    if ((mb_width != 1 && mb_width != 2 && mb_width != 4 && mb_width != 8) ||
                        int'(start_bank) >= BANKS || y_bytes == 0 || cb_bytes == 0 || cr_bytes == 0) begin
                        status <= 1;
                        state <= RESULT;
                    end else begin
                        clean[start_bank] <= 0;
                        final_read_row[start_bank] <= 9'((10'(mb_width) << 6) - 10'd1);
                        state <= READ_CLEAR && clean[start_bank] ? START_PLANE : CLEAR;
                    end
                end
                CLEAR: begin
                    clear_row <= clear_row + 1'b1;
                    if (READ_CLEAR ? clear_row == 511 : 10'(clear_row) + 10'd1 == total_rows)
                        state <= START_PLANE;
                end
                START_PLANE: if (entropy_start_ready)
                    state <= DECODE;
                DECODE: begin
                    if (accepted) begin
                        remaining <= remaining - 1'b1;
                        if (in_last != expected_slice_last)
                            frame_error <= 1;
                    end
                    if (entropy_status_valid) begin
                        if (entropy_status != 0 || frame_error || remaining != 0) begin
                            status <= entropy_status != 0 ? entropy_status : 2;
                            state <= RESULT;
                        end else if (plane == 2) begin
                            status <= 0;
                            state <= RESULT;
                        end else begin
                            remaining <= plane == 0 ? cb_length : cr_length;
                            plane <= plane + 1'b1;
                            state <= START_PLANE;
                        end
                    end
                end
                RESULT: if (status_ready)
                    state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
