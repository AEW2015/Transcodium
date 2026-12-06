`timescale 1ns/1ps

// Gather reconstructed references for one 32/16 luma or 16/8 chroma TU.
// The subset is one intra slice, one tile, and a 32x32 luma CTU.
module hevc_natural_intra_edges #(
    parameter int WIDTH = 3840, HEIGHT = 2160, MIN_LOG2 = 4,
    localparam int CTU_LOG2 = MIN_LOG2+1
) (
    input logic clk, reset,
    input logic start,
    input logic [12:0] origin_x, origin_y,
    input logic [2:0] log2_size,
    input logic [5:0] mode,
    input logic strong_smoothing,
    input logic write_valid,
    input logic [12:0] write_x, write_y,
    input logic [31:0] write_data,
    output logic edges_valid,
    output logic [519:0] top_edge, left_edge
);
    typedef enum logic [2:0] {
        IDLE, PREPARE_REQUEST, REQUEST, RESPONSE, STORE, SUBSTITUTE, SELECT_FILTER, COMPLETE
    } state_t;
    localparam int SMALL_EDGE = 2 << MIN_LOG2;
    localparam int LARGE_EDGE = 2*SMALL_EDGE;
    state_t state;
    logic [7:0] tap, first_tap;
    logic [7:0] two_sides, final_tap;
    logic have_sample;
    logic [7:0] first_sample, preceding;
    logic [7:0] replaced [0:2*LARGE_EDGE];
    logic [7:0] substituted [0:2*LARGE_EDGE];
    logic [7:0] raw_edge [0:2*LARGE_EDGE];
    logic [63:0] samples, padded;
    logic [7:0] available, mask, next_mask;
    logic [63:0] received_samples;
    logic [7:0] received_available;
    logic request_ready, response_valid, vertical, request_vertical, group_have;
    logic [7:0] group_first_tap, group_first_sample, group_last;
    logic filter_on, strong_on, use_filter, use_strong;
    logic signed [14:0] next_x, next_y;
    logic [12:0] request_x, request_y;
    wire large_block = log2_size == 3'(MIN_LOG2+1);

    function automatic bit prior(input logic signed [14:0] x, y);
        if (x < 0 || x >= 15'(WIDTH) || y < 0 || y >= 15'(HEIGHT)) return 0;
        if (y[12:CTU_LOG2] != origin_y[12:CTU_LOG2])
            return y[12:CTU_LOG2] < origin_y[12:CTU_LOG2];
        if (x[12:CTU_LOG2] != origin_x[12:CTU_LOG2])
            return x[12:CTU_LOG2] < origin_x[12:CTU_LOG2];
        return {y[MIN_LOG2],x[MIN_LOG2]} < {origin_y[MIN_LOG2],origin_x[MIN_LOG2]};
    endfunction

    for (genvar j=0; j<=2*LARGE_EDGE; j++) begin : substitute_tap
        assign substituted[j] = !have_sample ? 8'd128 : 8'(j) < first_tap ? first_sample : replaced[j];
        always_ff @(posedge clk)
            if (state == SUBSTITUTE) raw_edge[j] <= substituted[j];
    end

    function automatic int magnitude(input int value);
        return value < 0 ? -value : value;
    endfunction

    assign two_sides = large_block ? 8'(LARGE_EDGE) : 8'(SMALL_EDGE);
    assign final_tap = large_block ? 8'(2*LARGE_EDGE) : 8'(2*SMALL_EDGE);
    assign vertical = tap < two_sides;
    assign next_x = $signed({2'b00,origin_x}) - 15'sd1 +
                    (vertical ? 15'sd0 : 15'(tap)-15'(two_sides));
    assign next_y = $signed({2'b00,origin_y}) - 15'sd1 +
                    (vertical ? 15'(two_sides)-15'(tap) : 15'sd0);
    assign edges_valid = state == COMPLETE;

    always_comb begin
        for (int lane=0; lane<8; lane++)
            next_mask[lane] = (lane == 0 || tap != final_tap) &&
                prior(next_x + (vertical ? 15'sd0 : 15'(lane)),
                      next_y - (vertical ? 15'(lane) : 15'sd0));
    end

    hevc_luma_boundary_cache #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .BLOCK_LOG2(MIN_LOG2),
                              .LINE_LOCAL(1), .REGISTERED_REQUEST(1)) cache (
        .clk, .reset, .write_mask({4{write_valid}}), .write_x, .write_y, .write_data,
        .request_valid(state == REQUEST && |mask), .request_ready,
        .request_x, .request_y, .request_vertical,
        .request_mask(mask), .response_valid, .response_ready(state == RESPONSE),
        .response_available(available), .response_samples(samples)
    );

    always_comb begin
        group_have = have_sample;
        group_first_tap = first_tap;
        group_first_sample = first_sample;
        group_last = preceding;
        for (int lane=0; lane<8; lane++) begin
            if (state == STORE && received_available[lane]) begin
                group_last = received_samples[8*lane+:8];
                if (!group_have) begin
                    group_have = 1;
                    group_first_tap = tap + 8'(lane);
                    group_first_sample = group_last;
                end
            end
            padded[8*lane+:8] = group_last;
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            tap <= 0;
            have_sample <= 0;
            preceding <= 128;
            first_tap <= 0;
            first_sample <= 128;
        end else if (start) begin
            state <= PREPARE_REQUEST;
            tap <= 0;
            have_sample <= 0;
            preceding <= 128;
            first_tap <= 0;
            first_sample <= 128;
        end else if (state == PREPARE_REQUEST) begin
            // Keep the geometry and availability calculation off the write enables.
            request_x <= next_x[12:0];
            request_y <= next_y[12:0];
            request_vertical <= vertical;
            mask <= next_mask;
            state <= REQUEST;
        end else if (state == RESPONSE && response_valid) begin
            // Split the BRAM output and bank selection from the substitution chain.
            received_samples <= samples;
            received_available <= available;
            state <= STORE;
        end else if ((state == REQUEST && !(|mask)) || state == STORE) begin
            have_sample <= group_have;
            first_tap <= group_first_tap;
            first_sample <= group_first_sample;
            preceding <= group_last;
            for (int lane=0; lane<8; lane++)
                if (lane == 0 || tap != final_tap)
                    replaced[{tap[7:3],3'(lane)}] <= padded[8*lane+:8];
            if (tap == final_tap) state <= SUBSTITUTE;
            else begin
                tap <= tap + 8;
                state <= PREPARE_REQUEST;
            end
        end else if (state == REQUEST && request_ready) state <= RESPONSE;
        else if (state == SUBSTITUTE) state <= SELECT_FILTER;
        else if (state == SELECT_FILTER) begin
            use_filter <= filter_on;
            use_strong <= strong_on;
            state <= COMPLETE;
        end
    end

    always_comb begin
        int distance_h, distance_v, threshold;
        distance_h = magnitude(int'(mode)-10);
        distance_v = magnitude(int'(mode)-26);
        threshold = log2_size == 5 ? 0 : log2_size == 4 ? 1 : 7;
        filter_on = MIN_LOG2 == 4 && mode != 1 && distance_h > threshold && distance_v > threshold;
        strong_on = 0;
        if (MIN_LOG2 == 4)
            strong_on = strong_smoothing && log2_size == 5 &&
                magnitude(int'(raw_edge[64])+int'(raw_edge[128])-2*int'(raw_edge[96])) < 8 &&
                magnitude(int'(raw_edge[64])+int'(raw_edge[0])-2*int'(raw_edge[32])) < 8;
    end

    function automatic logic [7:0] weak_sample(input logic [7:0] before_tap, tap_value, after_tap);
        logic [9:0] sum;
        sum = 10'(before_tap) + (10'(tap_value) << 1) + 10'(after_tap) + 10'd2;
        return sum[9:2];
    endfunction

    wire signed [8:0] top_slope = $signed({1'b0,raw_edge[2*LARGE_EDGE]}) -
                                  $signed({1'b0,raw_edge[LARGE_EDGE]});
    wire signed [8:0] left_slope = $signed({1'b0,raw_edge[0]}) -
                                   $signed({1'b0,raw_edge[LARGE_EDGE]});
    wire signed [14:0] smooth_origin = $signed({1'b0,raw_edge[LARGE_EDGE],6'b0}) + 15'sd32;
    // The two supported sizes give each tap two static addresses. Select
    // after filtering to avoid a general 129-to-1 mux on every output tap.
    for (genvar i=0; i<=64; i++) begin : edge_tap
        logic [7:0] small_top, small_left, large_top, large_left;
        if (i <= SMALL_EDGE) begin : small_extent
            localparam int TOP = SMALL_EDGE+i, LEFT = SMALL_EDGE-i;
            if (i < SMALL_EDGE) begin : interior
                assign small_top = use_filter ?
                    weak_sample(raw_edge[TOP-1],raw_edge[TOP],raw_edge[TOP+1]) : raw_edge[TOP];
                assign small_left = use_filter ?
                    weak_sample(raw_edge[LEFT-1],raw_edge[LEFT],raw_edge[LEFT+1]) : raw_edge[LEFT];
            end else begin : endpoint
                assign small_top = raw_edge[TOP];
                assign small_left = raw_edge[LEFT];
            end
        end else assign {small_top,small_left} = '0;

        if (i <= LARGE_EDGE) begin : large_extent
            localparam int TOP = LARGE_EDGE+i, LEFT = LARGE_EDGE-i;
            logic [7:0] weak_top, weak_left;
            if (i < LARGE_EDGE) begin : interior
                assign weak_top = use_filter ?
                    weak_sample(raw_edge[TOP-1],raw_edge[TOP],raw_edge[TOP+1]) : raw_edge[TOP];
                assign weak_left = use_filter ?
                    weak_sample(raw_edge[LEFT-1],raw_edge[LEFT],raw_edge[LEFT+1]) : raw_edge[LEFT];
            end else begin : endpoint
                assign weak_top = raw_edge[TOP];
                assign weak_left = raw_edge[LEFT];
            end
            if (MIN_LOG2 == 4) begin : strong_filter
                (* use_dsp = "no" *) wire signed [14:0] top_sum = smooth_origin + i*top_slope;
                (* use_dsp = "no" *) wire signed [14:0] left_sum = smooth_origin + i*left_slope;
                assign large_top = use_filter && use_strong ? top_sum[13:6] : weak_top;
                assign large_left = use_filter && use_strong ? left_sum[13:6] : weak_left;
            end else begin : weak_only
                assign large_top = weak_top;
                assign large_left = weak_left;
            end
        end else assign {large_top,large_left} = '0;

        assign top_edge[8*i+:8] = edges_valid ? (large_block ? large_top : small_top) : 8'd0;
        assign left_edge[8*i+:8] = edges_valid ? (large_block ? large_left : small_left) : 8'd0;
    end
endmodule
