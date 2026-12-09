`timescale 1ns/1ps

module av1_adaptive_tile #(
    parameter int CONTEXT_ADDRESS_WIDTH = 4,
    parameter int BYTE_ADDRESS_WIDTH = 13,
    parameter bit PACKED_ULTRARAM = 0,
    parameter bit NO_FLUSH_FAST_PATH = 0,
    parameter bit RETIRE_NO_FLUSH_AT_COMMIT = 0
) (
    input logic clk, reset,
    input logic load_valid,
    output logic load_ready,
    input logic [CONTEXT_ADDRESS_WIDTH-1:0] load_address,
    input logic [255:0] load_cdf,
    input logic start,
    input logic in_valid,
    output logic in_ready,
    input logic [CONTEXT_ADDRESS_WIDTH-1:0] in_address,
    input logic [3:0] in_symbol, in_max_symbol,
    input logic adapt,
    input logic finish,
    output logic finish_ready,
    output logic done, error,
    input logic [BYTE_ADDRESS_WIDTH-1:0] read_address,
    output logic [7:0] read_data,
    output logic [BYTE_ADDRESS_WIDTH:0] size
);
    logic active, bank_idle, bank_ready, cdf_valid, writer_ready;
    logic [15:0] fl, fh;
    logic [3:0] symbol, max_symbol;
    wire begin_tile = start && !active;
    wire accept_finish = finish && finish_ready;

    assign load_ready = !active && !start && bank_idle;
    assign in_ready = active && !error && bank_ready && !finish;
    assign finish_ready = active && bank_idle && writer_ready;

    av1_cdf_bank #(.ADDRESS_WIDTH(CONTEXT_ADDRESS_WIDTH)) contexts (
        .clk, .reset(reset || (active && error)),
        .load_valid(load_valid && load_ready), .load_ready(bank_idle),
        .load_address, .load_cdf, .in_valid(in_valid && in_ready), .in_ready(bank_ready),
        .in_address, .in_symbol, .in_max_symbol, .adapt,
        .out_valid(cdf_valid), .out_ready(writer_ready), .fl, .fh, .symbol, .max_symbol
    );
    tile_bytes #(.AW(BYTE_ADDRESS_WIDTH), .PACKED_ULTRARAM(PACKED_ULTRARAM),
        .NO_FLUSH_FAST_PATH(NO_FLUSH_FAST_PATH),
        .RETIRE_NO_FLUSH_AT_COMMIT(RETIRE_NO_FLUSH_AT_COMMIT)) writer (
        .clk, .reset, .start(begin_tile), .submit(cdf_valid && writer_ready),
        .finish(accept_finish), .fl, .fh, .symbol, .max_symbol, .ready(writer_ready),
        .done, .error, .read_address, .read_data, .size
    );

    always_ff @(posedge clk) begin
        if (reset || done || error)
            active <= 0;
        if (!reset && begin_tile)
            active <= 1;
    end
endmodule
