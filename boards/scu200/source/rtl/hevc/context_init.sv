`timescale 1ns/1ps
// Main-profile context initialization for one context-table entry.
module hevc_context_init (
    input  logic [7:0] init_value,
    input  logic [5:0] slice_qp_y,
    output logic [5:0] probability,
    output logic mps
);
    logic signed [7:0] slope, intercept;
    logic signed [13:0] slope_product, unclipped;
    logic [6:0] state_value;

    always_comb begin
        slope = $signed({4'b0, init_value[7:4]}) * 8'sd5 - 8'sd45;
        // Zero-extend the 7-bit positive quantity before converting to signed.
        intercept = $signed({1'b0, init_value[3:0], 3'b000}) - 8'sd16;
        slope_product = slope * $signed({8'b0, slice_qp_y > 51 ? 6'd51 : slice_qp_y});
        unclipped = (slope_product >>> 4) + 14'(intercept);
        state_value = unclipped <= 1 ? 7'd1 : unclipped >= 126 ? 7'd126 : unclipped[6:0];
        mps = state_value >= 64;
        probability = mps ? state_value[5:0] : 6'd63 - state_value[5:0];
    end
endmodule

// Precompute one context per clock for a caller-owned context table. The
// caller supplies the initialization ROM indexed by init_index.
module hevc_context_preload #(
    parameter int CONTEXTS = 114,
    localparam int INDEX_BITS = $clog2(CONTEXTS)
) (
    input logic clk, reset, slice_start,
    input logic [5:0] slice_qp,
    output logic [INDEX_BITS-1:0] init_index,
    input logic [7:0] init_value,
    output logic busy, write_valid,
    output logic [INDEX_BITS-1:0] write_index,
    output logic [6:0] write_value
);
    logic issuing, init_valid;
    logic [INDEX_BITS-1:0] captured_index;
    logic [7:0] captured_value;
    logic [5:0] qp, probability;
    logic mps;

    assign busy = issuing || init_valid || write_valid;

    hevc_context_init init (
        .init_value(captured_value), .slice_qp_y(qp), .probability, .mps
    );

    always_ff @(posedge clk) begin
        if (reset || slice_start) begin
            issuing <= !reset;
            init_index <= 0;
            init_valid <= 0;
            write_valid <= 0;
            if (slice_start) qp <= slice_qp;
        end else begin
            init_valid <= issuing;
            write_valid <= init_valid;
            if (issuing) begin
                captured_index <= init_index;
                captured_value <= init_value;
                if (init_index == INDEX_BITS'(CONTEXTS-1)) issuing <= 0;
                else init_index <= init_index+1'b1;
            end
            if (init_valid) begin
                write_index <= captured_index;
                write_value <= {probability,mps};
            end
        end
    end
endmodule
