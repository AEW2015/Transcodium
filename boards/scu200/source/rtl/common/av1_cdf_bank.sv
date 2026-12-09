`timescale 1ns/1ps

// One entropy lane owns this context store. Load the selected frame/tile
// defaults before submitting symbols. A context update commits with the
// bounds accepted by the arithmetic coder.
module av1_cdf_bank #(
    parameter int ADDRESS_WIDTH = 4
) (
    input logic clk, reset,
    input logic load_valid,
    output logic load_ready,
    input logic [ADDRESS_WIDTH-1:0] load_address,
    input logic [255:0] load_cdf,
    input logic in_valid,
    output logic in_ready,
    input logic [ADDRESS_WIDTH-1:0] in_address,
    input logic [3:0] in_symbol, in_max_symbol,
    input logic adapt,
    output logic out_valid,
    input logic out_ready,
    output logic [15:0] fl, fh,
    output logic [3:0] symbol, max_symbol
);
    logic [261:0] contexts [0:(1<<ADDRESS_WIDTH)-1];
    logic [261:0] current, updated;
    logic [ADDRESS_WIDTH-1:0] address;
    logic [3:0] pending_symbol, pending_maximum;
    logic pending_adapt;
    logic busy, update_valid, update_ready;
    wire load = load_valid && load_ready;
    wire accept = in_valid && in_ready;
    wire retire = out_valid && out_ready && !reset;

    assign load_ready = !busy && !reset;
    assign in_ready = load_ready && !load_valid;

    av1_cdf_update update_context (
        .clk, .reset, .in_valid(update_valid), .in_ready(update_ready),
        .in_cdf(current[255:0]), .in_count(current[261:256]),
        .in_symbol(pending_symbol), .in_max_symbol(pending_maximum), .adapt(pending_adapt),
        .out_valid, .out_ready, .out_cdf(updated[255:0]), .out_count(updated[261:256]),
        .fl, .fh, .symbol, .max_symbol
    );

    always_ff @(posedge clk) begin
        if (accept) current <= contexts[in_address];
        if (load || (retire && pending_adapt))
            contexts[load ? load_address : address] <= load ? {6'd0, load_cdf} : updated;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            busy <= 0;
            update_valid <= 0;
        end else if (accept) begin
            address <= in_address;
            pending_symbol <= in_symbol;
            pending_maximum <= in_max_symbol;
            pending_adapt <= adapt;
            busy <= 1;
            update_valid <= 1;
        end else if (update_valid && update_ready) begin
            update_valid <= 0;
        end else if (retire) begin
            busy <= 0;
        end
    end
endmodule
