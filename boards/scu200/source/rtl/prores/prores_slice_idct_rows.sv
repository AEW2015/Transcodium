`timescale 1ns/1ps

// Transform one completed bank. Keep the scaled matrices stable until done.
// Prefetch the next coefficient row while the IDCT is busy.
module prores_slice_idct_rows #(
    parameter int BANKS = 2,
    parameter bit INTERLEAVED = 0,
    parameter bit PARALLEL_PASSES = 0,
    localparam int BANK_BITS = BANKS > 1 ? $clog2(BANKS) : 1
) (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic [BANK_BITS-1:0] start_bank,
    input logic [3:0] mb_width,
    input logic [7:0][7:0][15:0] scaled_y, scaled_uv,

    output logic read_enable,
    output logic [BANK_BITS-1:0] read_bank,
    output logic [8:0] read_row,
    input logic [7:0][15:0] read_levels,

    output logic out_valid,
    input logic out_ready,
    output logic [7:0][9:0] out_pixel,
    output logic [1:0] out_plane,
    output logic [4:0] out_block,
    output logic [2:0] out_row,
    output logic done_valid,
    input logic done_ready
);
    typedef enum logic [1:0] {IDLE, TRANSFORM, RESULT} state_t;
    state_t state;
    logic [9:0] luma_rows, end_cb, total_rows, next_request, next_output;
    logic [7:0][15:0] row_weights;
    logic row_valid, row_ready;
    wire [9:0] local_row = next_output < luma_rows ? next_output :
                           next_output < end_cb ? next_output - luma_rows : next_output - end_cb;

    assign start_ready = state == IDLE;
    assign done_valid = state == RESULT;
    assign read_enable = state == TRANSFORM && next_request < total_rows && (!row_valid || row_ready);
    assign read_row = next_request[8:0];
    assign out_plane = next_output < luma_rows ? 0 : next_output < end_cb ? 1 : 2;
    assign out_block = local_row[7:3];
    assign out_row = local_row[2:0];

    if (INTERLEAVED) begin : shared_vectors
        prores_idct8_interleaved #(.PARALLEL_PASSES(PARALLEL_PASSES)) transform (
            .clk, .reset, .in_valid(row_valid), .in_ready(row_ready),
            .in_level(read_levels), .in_weight(row_weights),
            .out_valid, .out_ready, .out_pixel, .out_last()
        );
    end else begin : serial_vectors
        prores_idct8 transform (
            .clk, .reset, .in_valid(row_valid), .in_ready(row_ready),
            .in_level(read_levels), .in_weight(row_weights),
            .out_valid, .out_ready, .out_pixel, .out_last()
        );
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            row_valid <= 0;
        end else begin
            case (state)
                IDLE: if (start_valid) begin
                    state <= TRANSFORM;
                    read_bank <= start_bank;
                    luma_rows <= 10'(mb_width) << 5;
                    end_cb <= (10'(mb_width) << 5) + (10'(mb_width) << 4);
                    total_rows <= 10'(mb_width) << 6;
                    next_request <= 0;
                    next_output <= 0;
                end
                TRANSFORM: begin
                    if (!row_valid || row_ready)
                        row_valid <= read_enable;
                    if (read_enable) begin
                        row_weights <= next_request < luma_rows ? scaled_y[read_row[2:0]] :
                                                                   scaled_uv[read_row[2:0]];
                        next_request <= next_request + 1'b1;
                    end
                    if (out_valid && out_ready) begin
                        next_output <= next_output + 1'b1;
                        if (next_output + 10'd1 == total_rows)
                            state <= RESULT;
                    end
                end
                RESULT: if (done_ready)
                    state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
