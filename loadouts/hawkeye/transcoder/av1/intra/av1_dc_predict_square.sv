// AV1 8-bit square DC_PRED from reconstructed top and left samples.
module av1_dc_predict_square #(
    parameter int SIZE = 32
) (
    input  logic        clk, rst,
    input  logic        req_valid,
    output logic        req_ready,
    input  logic [8*SIZE-1:0] top_border, left_border,
    input  logic        top_available, left_available,
    input  logic        tile_top, tile_left,
    output logic        dc_valid,
    input  logic        dc_ready,
    output logic [7:0]  dc_value
);
    localparam int LOG_SIZE = $clog2(SIZE);
    localparam int SUM_BITS = LOG_SIZE + 8;
    localparam int GROUPS = SIZE / 4;
    typedef logic [9:0] partial_t;
    typedef logic [SUM_BITS-1:0] sum_t;
    typedef logic [SUM_BITS:0] combined_t;

    logic partial_valid, partial_ready, result_ready;
    logic top_valid, left_valid;
    partial_t top_partial [0:GROUPS-1], left_partial [0:GROUPS-1];
    sum_t top_sum, left_sum, rounded_top, rounded_left;
    combined_t rounded_both;
    logic [7:0] average;

    assign result_ready = !dc_valid || dc_ready;
    assign partial_ready = !partial_valid || result_ready;
    assign req_ready = !rst && partial_ready;

    function automatic partial_t add_four(input logic [31:0] edge_samples);
        logic [8:0] first, second;
        first = {1'b0, edge_samples[7:0]} + {1'b0, edge_samples[15:8]};
        second = {1'b0, edge_samples[23:16]} + {1'b0, edge_samples[31:24]};
        return {1'b0, first} + {1'b0, second};
    endfunction

    function automatic sum_t reduce_edge(input partial_t partials [0:GROUPS-1]);
        sum_t first_quad, last_quad;
        first_quad = (sum_t'(partials[0]) + sum_t'(partials[1])) + (sum_t'(partials[2]) + sum_t'(partials[3]));
        if (GROUPS == 4) return first_quad;
        last_quad = (sum_t'(partials[GROUPS-4]) + sum_t'(partials[GROUPS-3])) +
                    (sum_t'(partials[GROUPS-2]) + sum_t'(partials[GROUPS-1]));
        return first_quad + last_quad;
    endfunction

    for (genvar group = 0; group < GROUPS; ++group) begin : edges
        always_ff @(posedge clk) begin
            if (req_valid && req_ready) begin
                top_partial[group] <= add_four(top_border[group*32 +: 32]);
                left_partial[group] <= add_four(left_border[group*32 +: 32]);
            end
        end
    end

    assign top_sum = reduce_edge(top_partial);
    assign left_sum = reduce_edge(left_partial);
    assign rounded_top = top_sum + sum_t'(SIZE / 2);
    assign rounded_left = left_sum + sum_t'(SIZE / 2);
    assign rounded_both = combined_t'(top_sum) + combined_t'(left_sum) + combined_t'(SIZE);

    always_comb begin
        case ({top_valid, left_valid})
            2'b10: average = 8'(rounded_top >> LOG_SIZE);
            2'b01: average = 8'(rounded_left >> LOG_SIZE);
            2'b11: average = 8'(rounded_both >> (LOG_SIZE + 1));
            default: average = 8'd128;
        endcase
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            partial_valid <= 1'b0;
            dc_valid <= 1'b0;
        end else begin
            if (partial_ready) begin
                partial_valid <= req_valid;
                if (req_valid) begin
                    top_valid <= top_available && !tile_top;
                    left_valid <= left_available && !tile_left;
                end
            end
            if (result_ready) begin
                dc_valid <= partial_valid;
                if (partial_valid) dc_value <= average;
            end
        end
    end

    if (SIZE != 16 && SIZE != 32) begin : invalid_size
        initial $fatal(1, "DC prediction supports square 16- and 32-sample borders");
    end
endmodule
