`timescale 1ns/1ps

// Convert a descending AV1 CDF to arithmetic-coder bounds and return the
// updated context. Only entries before the final symbol are adapted.
module av1_cdf_update (
    input logic clk, reset,
    input logic in_valid,
    output logic in_ready,
    input logic [255:0] in_cdf,
    input logic [5:0] in_count,
    input logic [3:0] in_symbol, in_max_symbol,
    input logic adapt,
    output logic out_valid,
    input logic out_ready,
    output logic [255:0] out_cdf,
    output logic [5:0] out_count,
    output logic [15:0] fl, fh,
    output logic [3:0] symbol, max_symbol
);
    wire [2:0] rate = 3'd4 + {1'b0,in_count[5:4]} + 3'(in_max_symbol >= 3);

    assign in_ready = !out_valid || out_ready;
    always_ff @(posedge clk) begin
        if (reset) begin
            out_valid <= 0;
        end else if (in_ready) begin
            out_valid <= in_valid;
            if (in_valid) begin
                fl <= in_symbol == 0 ? 16'd32768 : in_cdf[16*(in_symbol-1'b1)+:16];
                fh <= in_cdf[16*in_symbol+:16];
                symbol <= in_symbol;
                max_symbol <= in_max_symbol;
                out_count <= in_count + 6'(adapt && in_count < 32);
            end
        end
    end

    for (genvar index = 0; index < 16; ++index) begin : entries
        wire [15:0] previous = in_cdf[16*index+:16];
        always_ff @(posedge clk) begin
            if (!reset && in_ready && in_valid) begin
                if (!adapt || index >= in_max_symbol)
                    out_cdf[16*index+:16] <= previous;
                else if (index < in_symbol)
                    out_cdf[16*index+:16] <= previous + ((16'd32768 - previous) >> rate);
                else
                    out_cdf[16*index+:16] <= previous - (previous >> rate);
            end
        end
    end
endmodule
