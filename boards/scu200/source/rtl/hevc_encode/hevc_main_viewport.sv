`timescale 1ns/1ps

// Timing candidate for the fixed 128x64, QP 26, DC-only Main IDR path.
// Input is one four-sample word in CTU Y16x16/Cb8x8/Cr8x8 order.
// The predictor issues four source samples or one reconstructed edge sample.
module hevc_main_viewport (
    input logic clk, reset,
    input logic start,
    output logic start_ready,
    input logic pixel_valid,
    output logic pixel_ready,
    input logic [31:0] pixel_data,
    input logic pixel_last,
    output logic byte_valid,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last, error
);
    typedef enum logic [4:0] {
        IDLE, LOAD_EDGES, FILTER_EDGES,
        COLLECT, COLLECT_DRAIN, QUANT_BIAS, QUANT_PRODUCT, QUANT_LEVEL,
        INVERSE_PRODUCT, INVERSE_ROUND, STASH_RIGHT, STASH_BOTTOM,
        EDGE_DRAIN, DISCARD, PUBLISH, DRAIN
    } state_t;
    typedef enum logic [1:0] {SOURCE, RIGHT_EDGE, BOTTOM_EDGE} sample_kind_t;
    typedef struct packed {
        sample_kind_t kind;
        logic last;
        logic [3:0] index;
        logic [6:0] line_column;
        logic [9:0] pixel_sum;
    } sample_tag_t;
    state_t state;

    logic [2:0] column;
    logic [1:0] row, component;
    logic [4:0] tap, side, x, y;
    logic [2:0] log2_size;
    logic [7:0] origin, plane_width;
    (* ram_style = "block" *) logic [7:0] top_line [0:1023];
    logic [7:0] left_column [0:2][0:15];
    logic [7:0] top_raw [0:18], left_raw [0:18];
    logic [7:0] top_ref [0:16], left_ref [0:16];
    logic [8:0] top_position;
    logic [6:0] top_read_x;
    logic [9:0] top_read_address;
    logic [3:0] left_position;
    logic [7:0] top_at_address, left_at_address, left_at_store, corner;
    logic [4:0] address_tap, store_tap;
    logic [1:0] tap_valid;
    wire issue_tap = state == LOAD_EDGES && tap <= side + 5'd2;

    logic signed [16:0] sum_residual;
    logic [16:0] absolute_sum;
    logic [15:0] numerator;
    logic negative_sum;
    (* use_dsp = "yes" *) logic [31:0] quant_product;
    logic [9:0] quant_magnitude;
    logic signed [9:0] coded_levels [0:31][0:2];
    logic signed [9:0] level, dc_residual;
    logic signed [17:0] inverse_product;

    logic final_pixel, final_tu_pixel, abort_frame, frame_error, writer_error;
    logic writer_start, levels_valid, levels_ready;
    logic [4:0] publish_index;
    logic issue;
    sample_kind_t issue_kind;
    logic [4:0] issue_x, issue_y;
    logic [4:0] valid_pipe;
    sample_tag_t tags [0:4];
    logic [4:0] left_weight, right_weight, top_weight, bottom_weight;
    logic [7:0] left_value, right_value, top_value [4], bottom_value;
    (* use_dsp = "yes" *) logic [12:0] left_product [4], right_product [4], top_product [4], bottom_product;
    logic [13:0] horizontal_sum [4], vertical_sum [4];
    logic [7:0] prediction [4], reconstructed;
    logic [9:0] prediction_sum;
    logic signed [16:0] source_delta;
    logic signed [10:0] corrected_sample;

    assign log2_size = component == 0 ? 3'd4 : 3'd3;
    assign side = 5'd1 << log2_size;
    assign origin = {5'd0, column} << log2_size;
    assign plane_width = component == 0 ? 8'd128 : 8'd64;
    assign final_tu_pixel = x == side - 5'd4 && y == side - 1'b1;
    assign final_pixel = row == 3 && column == 7 && component == 2 && final_tu_pixel;
    assign abort_frame = state == COLLECT && pixel_valid && pixel_last != final_pixel;
    assign start_ready = !reset && state == IDLE;
    assign pixel_ready = !reset && (state == COLLECT || state == DISCARD);
    assign error = frame_error || writer_error;
    assign writer_start = state == PUBLISH;
    assign levels_valid = state == DRAIN;

    assign top_position = {1'b0, origin} + 9'(tap) - 9'd1;
    assign top_read_x = tap == 0 && column == 0 ? 7'(origin) :
                        top_position < 9'(plane_width) ? 7'(top_position) : 7'(plane_width - 1'b1);
    assign left_position = tap >= side ? 4'(side - 1'b1) : 4'(tap - 1'b1);

    function automatic logic [7:0] filter_three(input logic [7:0] a, b, c);
        logic [9:0] sum;
        sum = 10'(a) + (10'(b) << 1) + 10'(c) + 10'd2;
        return sum[9:2];
    endfunction

    assign issue = !reset && ((state == COLLECT && pixel_valid && !abort_frame) ||
                              state == STASH_RIGHT || state == STASH_BOTTOM);
    assign issue_kind = state == STASH_RIGHT ? RIGHT_EDGE : state == STASH_BOTTOM ? BOTTOM_EDGE : SOURCE;
    assign issue_x = state == STASH_RIGHT ? side - 1'b1 : state == STASH_BOTTOM ? tap : x;
    assign issue_y = state == STASH_RIGHT ? tap : state == STASH_BOTTOM ? side - 1'b1 : y;
    assign corrected_sample = $signed({3'd0, prediction[0]}) + 11'(dc_residual);
    assign prediction_sum = 10'(prediction[0]) + 10'(prediction[1]) +
                            10'(prediction[2]) + 10'(prediction[3]);

    assign absolute_sum = sum_residual < 0 ? 17'(-sum_residual) : 17'(sum_residual);
    // Reachable biased magnitudes are <=65382 for luma and <=16371 for
    // chroma. The corresponding product slices equal floor(n/204 or n/102).
    assign quant_magnitude = component == 0 ? 10'(quant_product >> 23) : 10'(quant_product >> 21);

    hevc_main_viewport_writer writer (
        .clk, .reset, .start(writer_start), .levels_valid, .levels_ready,
        .level_y(coded_levels[publish_index][0]), .level_cb(coded_levels[publish_index][1]),
        .level_cr(coded_levels[publish_index][2]),
        .byte_valid, .byte_ready, .byte_data, .byte_last, .error(writer_error)
    );

    // Per-tap registered address and synchronous read. Gather and write
    // phases never overlap, allowing a single-port block RAM inference.
    always_ff @(posedge clk) begin
        if (!reset && valid_pipe[4] && tags[4].kind == BOTTOM_EDGE)
            top_line[{row[0], component, tags[4].line_column}] <= reconstructed;
        else if (state == LOAD_EDGES && tap_valid[0] && row != 0)
            top_at_address <= top_line[top_read_address];
    end

    // Gather one tap per clock after the address and synchronous read
    // latency. Keep the tap identity aligned with both reference edges.
    always_ff @(posedge clk) begin
        if (reset || state != LOAD_EDGES) tap_valid <= 0;
        else begin
            tap_valid <= {tap_valid[0], issue_tap};
            if (issue_tap) begin
                top_read_address <= {!row[0], component, top_read_x};
                left_at_address <= left_column[component][left_position];
                address_tap <= tap;
            end
            if (tap_valid[0]) begin
                left_at_store <= left_at_address;
                store_tap <= address_tap;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset || abort_frame) valid_pipe <= 0;
        else begin
            valid_pipe <= {valid_pipe[3:0], issue};
            if (issue) begin
                left_weight <= side - 1'b1 - issue_x;
                right_weight <= issue_x + 1'b1;
                top_weight <= side - 1'b1 - issue_y;
                bottom_weight <= issue_y + 1'b1;
                left_value <= left_ref[issue_y];
                right_value <= top_ref[side];
                for (int lane = 0; lane < 4; lane++) begin
                    if (lane == 0 || issue_kind == SOURCE)
                        top_value[lane] <= top_ref[issue_x + 5'(lane)];
                end
                bottom_value <= left_ref[side];
                tags[0].kind <= issue_kind;
                tags[0].last <= issue_kind == SOURCE ? final_tu_pixel : tap == side - 1'b1;
                tags[0].index <= 4'(tap);
                tags[0].line_column <= 7'(origin + 8'(tap));
                tags[0].pixel_sum <= 10'(pixel_data[7:0]) + 10'(pixel_data[15:8]) +
                                     10'(pixel_data[23:16]) + 10'(pixel_data[31:24]);
            end
            if (valid_pipe[0]) begin
                for (int lane = 0; lane < 4; lane++) begin
                    if (lane == 0 || tags[0].kind == SOURCE) begin
                        left_product[lane] <= (left_weight - 5'(lane)) * left_value;
                        right_product[lane] <= (right_weight + 5'(lane)) * right_value;
                        top_product[lane] <= top_weight * top_value[lane];
                    end
                end
                bottom_product <= bottom_weight * bottom_value;
                tags[1] <= tags[0];
            end
            if (valid_pipe[1]) begin
                for (int lane = 0; lane < 4; lane++) begin
                    horizontal_sum[lane] <= 14'(left_product[lane]) + 14'(right_product[lane]);
                    vertical_sum[lane] <= 14'(top_product[lane]) + 14'(bottom_product);
                end
                tags[2] <= tags[1];
            end
            if (valid_pipe[2]) begin
                for (int lane = 0; lane < 4; lane++)
                    prediction[lane] <= 8'((horizontal_sum[lane] + vertical_sum[lane] +
                                           14'(side)) >> (log2_size + 3'd1));
                tags[3] <= tags[2];
            end
            if (valid_pipe[3]) begin
                source_delta <= $signed({7'd0, tags[3].pixel_sum}) - $signed({7'd0, prediction_sum});
                reconstructed <= corrected_sample < 0 ? 8'd0 :
                                 corrected_sample > 255 ? 8'd255 : corrected_sample[7:0];
                tags[4] <= tags[3];
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            frame_error <= 0;
        end else begin
            if (valid_pipe[4] && !abort_frame) begin
                if (tags[4].kind == SOURCE) sum_residual <= sum_residual + source_delta;
                if (tags[4].kind == RIGHT_EDGE) left_column[component][tags[4].index] <= reconstructed;
            end
            case (state)
                IDLE: if (start) begin
                    state <= LOAD_EDGES;
                    column <= 0;
                    row <= 0;
                    component <= 0;
                    tap <= 0;
                    frame_error <= 0;
                end
                LOAD_EDGES: begin
                    if (issue_tap) begin
                        tap <= tap + 1'b1;
                        if (row == 0 && tap == 0)
                            corner <= column != 0 ? left_column[component][0] : 8'd128;
                    end
                    if (tap_valid[1]) begin
                        top_raw[store_tap] <= row != 0 ? top_at_address : corner;
                        if (store_tap == 0) begin
                            if (row != 0) corner <= top_at_address;
                            left_raw[store_tap] <= row != 0 ? top_at_address : corner;
                        end else begin
                            left_raw[store_tap] <= column != 0 ? left_at_store : corner;
                        end
                        if (store_tap == side + 5'd2) begin
                            tap <= 0;
                            state <= FILTER_EDGES;
                        end
                    end
                end
                FILTER_EDGES: begin
                    top_ref[tap] <= component == 0 ?
                        filter_three(top_raw[tap], top_raw[tap + 5'd1], top_raw[tap + 5'd2]) :
                        top_raw[tap + 5'd1];
                    left_ref[tap] <= component == 0 ?
                        filter_three(left_raw[tap], left_raw[tap + 5'd1], left_raw[tap + 5'd2]) :
                        left_raw[tap + 5'd1];
                    if (tap == side) begin
                        state <= COLLECT;
                        sum_residual <= 0;
                        x <= 0;
                        y <= 0;
                    end else tap <= tap + 1'b1;
                end
                COLLECT: if (pixel_valid) begin
                    if (abort_frame) begin
                        frame_error <= 1;
                        state <= pixel_last ? IDLE : DISCARD;
                    end else if (final_tu_pixel) state <= COLLECT_DRAIN;
                    else if (x == side - 5'd4) begin
                        x <= 0;
                        y <= y + 1'b1;
                    end else x <= x + 5'd4;
                end
                COLLECT_DRAIN: if (valid_pipe[4] && tags[4].last) state <= QUANT_BIAS;
                QUANT_BIAS: begin
                    numerator <= 16'(absolute_sum + (component == 0 ? 17'd102 : 17'd51));
                    negative_sum <= sum_residual < 0;
                    state <= QUANT_PRODUCT;
                end
                QUANT_PRODUCT: begin
                    quant_product <= numerator * (component == 0 ? 16'd41121 : 16'd20561);
                    state <= QUANT_LEVEL;
                end
                QUANT_LEVEL: begin
                    level <= negative_sum ? -$signed(quant_magnitude) : $signed(quant_magnitude);
                    state <= INVERSE_PRODUCT;
                end
                INVERSE_PRODUCT: begin
                    inverse_product <= 18'(level) * (component == 0 ? 18'sd102 : 18'sd204);
                    state <= INVERSE_ROUND;
                end
                INVERSE_ROUND: begin
                    dc_residual <= 10'((inverse_product + 18'sd65) >>> 7);
                    tap <= 0;
                    state <= STASH_RIGHT;
                end
                STASH_RIGHT: if (tap == side - 1'b1) begin
                    tap <= 0;
                    state <= STASH_BOTTOM;
                end else tap <= tap + 1'b1;
                STASH_BOTTOM: if (tap == side - 1'b1) state <= EDGE_DRAIN;
                              else tap <= tap + 1'b1;
                EDGE_DRAIN: if (valid_pipe[4] && tags[4].kind == BOTTOM_EDGE && tags[4].last) begin
                    coded_levels[{row, column}][component] <= level;
                    tap <= 0;
                    if (component != 2) begin
                        component <= component + 1'b1;
                        state <= LOAD_EDGES;
                    end else if (row == 3 && column == 7) begin
                        publish_index <= 0;
                        state <= PUBLISH;
                    end else begin
                        component <= 0;
                        column <= column + 1'b1;
                        if (column == 7) row <= row + 1'b1;
                        state <= LOAD_EDGES;
                    end
                end
                DISCARD: if (pixel_valid && pixel_last) state <= IDLE;
                PUBLISH: state <= DRAIN;
                DRAIN: begin
                    if (levels_ready) publish_index <= publish_index + 1'b1;
                    if (byte_valid && byte_ready && byte_last) state <= IDLE;
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
