`timescale 1ns/1ps

// Reconstruct one square transform block from pitched source and LAST
// surfaces. Quantized rows and visible reconstruction words are retired
// independently. The picture scheduler owns the surface write fence.
module av1_block_recon_ddr #(
    parameter int N = 16,
    parameter bit PACKED_ROWS = 0,
    localparam int RI = $clog2(N),
    localparam int WI = $clog2(N/4)
) (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic [63:0] source_address, reference_address, destination_address,
    input logic [15:0] pitch,
    input logic [RI:0] visible_rows,
    input logic inter,
    input logic [7:0] dc_pixel,
    input logic [14:0] round_dc, round_ac, quant_dc, quant_ac, dequant_dc, dequant_ac,

    output logic read_valid,
    input logic read_ready,
    output logic [63:0] read_address,
    input logic response_valid, response_error,
    output logic response_ready,
    input logic [31:0] response_word,
    input logic [127:0] response_source_pixels, response_reference_pixels,
    output logic write_valid,
    input logic write_ready,
    output logic [63:0] write_address,
    output logic [31:0] write_word,
    output logic [3:0] write_col, write_row,

    output logic level_valid,
    input logic level_ready,
    output logic [RI-1:0] level_row,
    output logic [18*N-1:0] level_values,
    output logic input_rows_done,
    output logic result_valid, result_good,
    input logic result_ready,
    output logic [8*N-1:0] bottom_pixels, right_pixels
);
    typedef enum logic [1:0] { IDLE, RECONSTRUCT, DRAIN, RESULT } state_t;
    state_t state;
    logic fetch_ready, fetch_valid, fetch_done, fetch_good, input_ready;
    logic [8*N-1:0] source_row, prediction_row, recon_column;
    logic q_valid, recon_valid;
    logic [RI-1:0] q_index, recon_index;
    logic [18*N-1:0] q_levels;
    logic [14:0] round_dc_q, round_ac_q, quant_dc_q, quant_ac_q, dequant_dc_q, dequant_ac_q;
    logic [18*N-1:0] stored_levels [N];
    logic [8*N-1:0] stored_columns [N];
    logic [63:0] write_line;
    logic [15:0] write_stride;
    logic [RI-1:0] row_to_write, last_row;
    logic [WI-1:0] word_to_write;
    logic write_finished, levels_finished;
    wire last_word = (&word_to_write) && row_to_write == last_row;
    wire write_fire = write_valid && write_ready;
    wire levels_fire = level_valid && level_ready;
    wire start = start_valid && start_ready;
    wire destination_aligned = destination_address[1:0] == 0;

    if (N != 8 && N != 16) begin
        initial $fatal(1,"Unsupported AV1 block transform size");
    end

    assign start_ready = !reset && state == IDLE && fetch_ready;
    assign write_valid = !reset && state == DRAIN && !write_finished;
    assign write_address = write_line + (64'(word_to_write) << 2);
    assign write_col = 4'(word_to_write) << 2;
    assign write_row = 4'(row_to_write);
    assign level_valid = !reset && state == DRAIN && !levels_finished;
    assign level_values = stored_levels[level_row];
    assign input_rows_done = !reset && state == RECONSTRUCT && fetch_done && fetch_good;
    assign result_valid = !reset && state == RESULT;
    assign right_pixels = stored_columns[N-1];
    for (genvar column = 0; column < N; column++) begin : edge_pixels
        assign bottom_pixels[8*column+:8] = stored_columns[column][8*last_row+:8];
    end
    for (genvar lane = 0; lane < 4; lane++) begin : lanes
        wire [RI-1:0] column = {word_to_write,2'(lane)};
        assign write_word[8*lane+:8] = stored_columns[column][8*row_to_write+:8];
    end

    av1_block_rows #(.N(N), .PACKED_ROWS(PACKED_ROWS)) fetch (
        .clk, .reset, .start_valid(start && destination_aligned), .start_ready(fetch_ready),
        .source_address, .reference_address, .pitch, .visible_rows, .inter, .dc_pixel,
        .read_valid, .read_ready, .read_address, .response_valid, .response_error,
        .response_ready, .response_word, .response_source_pixels, .response_reference_pixels,
        .row_valid(fetch_valid), .row_ready(input_ready),
        .row_index(), .source_row, .prediction_row,
        .result_valid(fetch_done), .result_good(fetch_good), .result_ready(state == RECONSTRUCT)
    );
    recon_plane #(.N(N)) reconstruct (
        .clk, .reset(reset || (fetch_done && !fetch_good)),
        .in_valid(fetch_valid), .in_ready(input_ready), .source_row, .prediction_row,
        .round_dc(round_dc_q), .round_ac(round_ac_q), .quant_dc(quant_dc_q), .quant_ac(quant_ac_q),
        .dequant_dc(dequant_dc_q), .dequant_ac(dequant_ac_q), .q_valid, .q_row(q_index),
        .q_levels, .out_valid(recon_valid), .out_column(recon_index), .reconstructed_column(recon_column)
    );

    always_ff @(posedge clk) begin
        if (q_valid) stored_levels[q_index] <= q_levels;
        if (recon_valid) stored_columns[recon_index] <= recon_column;
        if (reset) state <= IDLE;
        else case (state)
            IDLE: if (start) begin
                round_dc_q <= round_dc;
                round_ac_q <= round_ac;
                quant_dc_q <= quant_dc;
                quant_ac_q <= quant_ac;
                dequant_dc_q <= dequant_dc;
                dequant_ac_q <= dequant_ac;
                write_line <= destination_address;
                write_stride <= pitch;
                row_to_write <= 0;
                last_row <= RI'(visible_rows - 1'b1);
                word_to_write <= 0;
                level_row <= 0;
                write_finished <= 0;
                levels_finished <= 0;
                result_good <= 0;
                state <= destination_aligned ? RECONSTRUCT : RESULT;
            end
            RECONSTRUCT: if (fetch_done && !fetch_good) state <= RESULT;
                         else if (recon_valid && (&recon_index)) state <= DRAIN;
            DRAIN: begin
                if (write_fire) begin
                    word_to_write <= word_to_write + 1'b1;
                    if (&word_to_write) begin
                        write_line <= write_line + 64'(write_stride);
                        row_to_write <= row_to_write + 1'b1;
                    end
                    if (last_word) write_finished <= 1;
                end
                if (levels_fire) begin
                    level_row <= level_row + 1'b1;
                    if (&level_row) levels_finished <= 1;
                end
                if (write_finished && levels_finished) begin
                    result_good <= 1;
                    state <= RESULT;
                end
            end
            RESULT: if (result_ready) state <= IDLE;
            default: state <= IDLE;
        endcase
    end
endmodule
