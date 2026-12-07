// JPEG-LS baseline for one 8-bit component, NEAR=0, default presets.
// The source supplies visible samples in raster order with no padding.
module jpegls_gray_encoder #(
    parameter int MAX_WIDTH = 2048
) (
    input  logic        clk, rst,
    input  logic        frame_valid,
    output logic        frame_ready, frame_error,
    input  logic [15:0] width, height,
    input  logic        sample_valid,
    output logic        sample_ready,
    input  logic [7:0]  sample,
    output logic        byte_valid,
    input  logic        byte_ready,
    output logic [7:0]  byte_data,
    output logic        byte_last
);
    typedef enum logic [3:0] {IDLE, INITIALIZE, HEADER, FIRST_COLUMN, NEIGHBOR,
                              INPUT_PIXEL, READ_CONTEXT, ENCODE_PIXEL, RUN_INTERRUPT,
                              FLUSH, DRAIN, EOI} state_t;
    typedef struct packed {
        logic        [13:0] a;
        logic signed  [9:0] b; // In run contexts this field stores Nn.
        logic signed  [7:0] c;
        logic         [6:0] n;
    } context_t;
    localparam int COLUMN_BITS = MAX_WIDTH > 1 ? $clog2(MAX_WIDTH) : 1;
    localparam context_t INITIAL_CONTEXT = {14'd4, 10'd0, 8'd0, 7'd1};

    state_t state, next_state;
    logic [7:0] line_pixels [0:MAX_WIDTH-1];
    // Keep the packed context representation explicit at the RAM boundary.
    logic [38:0] contexts [0:366];
    context_t context_in, context_out;
    logic [8:0] context_address, init_index;
    logic [15:0] frame_width, frame_height, column, row;
    logic [COLUMN_BITS-1:0] line_read_address;
    logic [7:0] line_read_data;
    logic [7:0] left, above, above_left, above_right, left_boundary, pixel;
    logic [4:0] run_index, header_index;
    logic [15:0] run_length, run_group;
    logic [3:0] run_bits;
    logic [7:0] header_byte, scan_byte;
    logic        run_mode, eoi_second, last_column, last_row;
    logic        run_equal, run_segment_full, run_sample, run_interrupt_type;
    logic        context_negative, reversed, escape, update_context, commit_pixel;
    logic        entropy_phase, chunk_ready, chunk_valid, flush_ready, flushed, scan_valid;
    logic [31:0] chunk_bits;
    logic [5:0]  chunk_count;
    logic signed [9:0] context_sum;
    logic signed [8:0] prediction, corrected, delta;
    logic signed [7:0] error_value;
    logic [7:0] abs_error;
    logic [8:0] mapped, quotient;
    logic [13:0] a_for_k;
    logic [3:0] k;
    logic [5:0] limit, max_quotient;
    logic        run_map;
    logic signed [9:0] adjusted_b, signed_n;

    jpegls_entropy_bytes entropy (
        .clk, .rst, .chunk_valid, .chunk_ready, .chunk_bits, .chunk_count,
        .flush_valid(state == FLUSH), .flush_ready, .done(flushed),
        .byte_valid(scan_valid), .byte_ready(entropy_phase && byte_ready), .byte_data(scan_byte)
    );

    function automatic logic signed [3:0] gradient_class(input logic signed [8:0] gradient);
        if (gradient <= -21)      gradient_class = -4;
        else if (gradient <= -7)  gradient_class = -3;
        else if (gradient <= -3)  gradient_class = -2;
        else if (gradient < 0)    gradient_class = -1;
        else if (gradient == 0)   gradient_class = 0;
        else if (gradient < 3)    gradient_class = 1;
        else if (gradient < 7)    gradient_class = 2;
        else if (gradient < 21)   gradient_class = 3;
        else                      gradient_class = 4;
    endfunction

    function automatic logic [3:0] run_order(input logic [4:0] index);
        case (index)
            0, 1, 2, 3: run_order = 0;
            4, 5, 6, 7: run_order = 1;
            8, 9, 10, 11: run_order = 2;
            12, 13, 14, 15: run_order = 3;
            16, 17: run_order = 4;
            18, 19: run_order = 5;
            20, 21: run_order = 6;
            22, 23: run_order = 7;
            24: run_order = 8;
            25: run_order = 9;
            26: run_order = 10;
            27: run_order = 11;
            28: run_order = 12;
            29: run_order = 13;
            30: run_order = 14;
            31: run_order = 15;
            default: run_order = 0;
        endcase
    endfunction

    assign frame_ready = !rst && state == IDLE;
    assign sample_ready = !rst && state == INPUT_PIXEL;
    assign entropy_phase = state == ENCODE_PIXEL || state == RUN_INTERRUPT ||
                           state == FLUSH || state == DRAIN || state == FIRST_COLUMN ||
                           state == NEIGHBOR || state == INPUT_PIXEL || state == READ_CONTEXT;
    assign byte_valid = !rst && (state == HEADER || state == EOI || (entropy_phase && scan_valid));
    assign byte_data = state == HEADER ? header_byte :
                       state == EOI ? (eoi_second ? 8'hd9 : 8'hff) : scan_byte;
    assign byte_last = byte_valid && state == EOI && eoi_second;
    assign last_column = column == frame_width - 16'd1;
    assign last_row = row == frame_height - 16'd1;
    assign line_read_address = state == FIRST_COLUMN ? '0 : COLUMN_BITS'(column + 16'd1);
    assign line_read_data = line_pixels[line_read_address];

    always_comb begin
        header_byte = 0;
        case (header_index)
            0, 2, 15: header_byte = 8'hff;
            1: header_byte = 8'hd8;
            3: header_byte = 8'hf7;
            5: header_byte = 8'd11;
            6, 18: header_byte = 8'd8;
            7: header_byte = frame_height[15:8];
            8: header_byte = frame_height[7:0];
            9: header_byte = frame_width[15:8];
            10: header_byte = frame_width[7:0];
            11, 12, 19, 20: header_byte = 8'd1;
            13: header_byte = 8'h11;
            16: header_byte = 8'hda;
            default: ;
        endcase
    end

    always_comb begin
        context_sum = 10'(gradient_class($signed({1'b0, above_right}) - $signed({1'b0, above}))) * 10'sd81
                    + 10'(gradient_class($signed({1'b0, above}) - $signed({1'b0, above_left}))) * 10'sd9
                    + 10'(gradient_class($signed({1'b0, above_left}) - $signed({1'b0, left})));
        context_negative = context_sum < 0;
        run_sample = run_mode || context_sum == 0;
        run_interrupt_type = left == above;
        if (run_sample)
            context_address = run_interrupt_type ? 9'd366 : 9'd365;
        else
            context_address = context_negative ? 9'(-context_sum) : 9'(context_sum);
    end

    always_comb begin
        if (above_left >= left && above_left >= above)
            prediction = $signed({1'b0, left < above ? left : above});
        else if (above_left <= left && above_left <= above)
            prediction = $signed({1'b0, left > above ? left : above});
        else
            prediction = $signed({1'b0, left}) + $signed({1'b0, above}) - $signed({1'b0, above_left});
        // The pre-clamp value needs one bit beyond the 9-bit +/-255 range.
        begin
            logic signed [9:0] bias_prediction;
            bias_prediction = 10'(prediction) +
                              (context_negative ? -10'($signed(context_in.c)) : 10'($signed(context_in.c)));
            if (bias_prediction < 0) corrected = 0;
            else if (bias_prediction > 255) corrected = 255;
            else corrected = 9'(bias_prediction);
        end
        if (state == RUN_INTERRUPT) begin
            corrected = $signed({1'b0, above});
            reversed = above < left;
        end else
            reversed = context_negative;
        delta = $signed({1'b0, pixel}) - corrected;
        error_value = reversed ? 8'(-delta) : 8'(delta);
        abs_error = error_value < 0 ? $unsigned(-error_value) : $unsigned(error_value);
        a_for_k = context_in.a;
        if (state == RUN_INTERRUPT && run_interrupt_type)
            a_for_k = a_for_k + {8'd0, context_in.n[6:1]};
        k = 0;
        for (int shift_index = 0; shift_index < 8; shift_index++)
            if ((14'(context_in.n) << shift_index) < a_for_k)
                k = 4'(shift_index + 1);

        run_bits = run_order(run_index);
        run_group = 16'd1 << run_bits;
        run_equal = pixel == left;
        run_segment_full = run_length + 16'd1 == run_group;
        signed_n = $signed({3'd0, context_in.n});
        run_map = (error_value < 0 && (k != 0 || ($signed(context_in.b) <<< 1) >= signed_n)) ||
                  (error_value > 0 && k == 0 && ($signed(context_in.b) <<< 1) < signed_n);
        if (state == RUN_INTERRUPT)
            mapped = {abs_error, 1'b0} - {8'd0, run_interrupt_type} - {8'd0, run_map};
        else begin
            mapped = {abs_error, 1'b0} - {8'd0, error_value[7]};
            if (k == 0 && ($signed(context_in.b) <<< 1) <= -signed_n)
                mapped = mapped ^ 9'd1;
        end
        limit = state == RUN_INTERRUPT ? 6'd31 - {2'd0, run_bits} : 6'd32;
        max_quotient = limit - 6'd9;
        quotient = mapped >> k;
        escape = quotient >= {3'd0, max_quotient};
    end

    always_comb begin
        context_out = context_in;
        if (state == RUN_INTERRUPT) begin
            context_out.a = context_in.a + (({5'd0, mapped} + 14'd1 - {13'd0, run_interrupt_type}) >> 1);
            context_out.b = context_in.b + (error_value < 0 ? 10'sd1 : 10'sd0);
        end else begin
            context_out.a = context_in.a + {6'd0, abs_error};
            context_out.b = context_in.b + 10'(error_value);
        end
        if (context_in.n == 64) begin
            context_out.a = context_out.a >> 1;
            context_out.b = $signed(context_out.b) >>> 1;
            context_out.n = context_out.n >> 1;
        end
        context_out.n = context_out.n + 7'd1;
        adjusted_b = $signed(context_out.b) + $signed({3'd0, context_out.n});
        if (state != RUN_INTERRUPT) begin
            if (adjusted_b <= 0) begin
                if (adjusted_b <= -$signed({3'd0, context_out.n}))
                    context_out.b = 10'sd1 - $signed({3'd0, context_out.n});
                else
                    context_out.b = adjusted_b;
                if (context_out.c != 8'h80)
                    context_out.c = context_out.c - 8'sd1;
            end else if ($signed(context_out.b) > 0) begin
                context_out.b = $signed(context_out.b) > $signed({3'd0, context_out.n}) ?
                                10'sd0 : context_out.b - $signed({3'd0, context_out.n});
                if (context_out.c != 127)
                    context_out.c = context_out.c + 8'sd1;
            end
        end
    end

    always_comb begin
        chunk_bits = 0;
        chunk_count = 0;
        chunk_valid = 0;
        commit_pixel = 0;
        update_context = 0;
        if (state == RUN_INTERRUPT || (state == ENCODE_PIXEL && !run_sample)) begin
            chunk_valid = 1;
            if (escape) begin
                chunk_bits = {23'd0, 1'b1, 8'(mapped - 9'd1)};
                chunk_count = limit;
            end else begin
                chunk_bits = (32'd1 << k) | (32'(mapped) & ((32'd1 << k) - 32'd1));
                chunk_count = {2'd0, k} + 6'(quotient) + 6'd1;
            end
            commit_pixel = chunk_ready;
            update_context = chunk_ready;
        end else if (state == ENCODE_PIXEL) begin
            if (!run_equal) begin
                chunk_bits = {16'd0, run_length};
                chunk_count = {2'd0, run_bits} + 6'd1;
                chunk_valid = 1;
            end else if (run_segment_full || last_column) begin
                chunk_bits = 1;
                chunk_count = 1;
                chunk_valid = 1;
                commit_pixel = chunk_ready;
            end else
                commit_pixel = 1;
        end
    end

    always_comb begin
        next_state = state;
        case (state)
            IDLE: if (frame_valid && width != 0 && height != 0 && 32'(width) <= MAX_WIDTH)
                next_state = INITIALIZE;
            INITIALIZE: if (init_index == 366) next_state = HEADER;
            HEADER: if (byte_ready && header_index == 24) next_state = FIRST_COLUMN;
            FIRST_COLUMN: next_state = NEIGHBOR;
            NEIGHBOR: next_state = INPUT_PIXEL;
            INPUT_PIXEL: if (sample_valid) next_state = READ_CONTEXT;
            READ_CONTEXT: next_state = ENCODE_PIXEL;
            ENCODE_PIXEL: if (run_sample && !run_equal && chunk_ready) next_state = RUN_INTERRUPT;
            FLUSH: if (flush_ready) next_state = DRAIN;
            DRAIN: if (flushed) next_state = EOI;
            EOI: if (byte_ready && eoi_second) next_state = IDLE;
            default: ;
        endcase
        if (commit_pixel)
            next_state = last_column ? (last_row ? FLUSH : FIRST_COLUMN) : NEIGHBOR;
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            frame_error <= 0;
        end else begin
            state <= next_state;
            frame_error <= state == IDLE && frame_valid && next_state == IDLE;
            case (state)
                IDLE: if (next_state == INITIALIZE) begin
                    frame_width <= width;
                    frame_height <= height;
                    column <= 0;
                    row <= 0;
                    left_boundary <= 0;
                    run_mode <= 0;
                    run_length <= 0;
                    run_index <= 0;
                    init_index <= 0;
                    header_index <= 0;
                end
                INITIALIZE: init_index <= init_index + 9'd1;
                HEADER: if (byte_ready) header_index <= header_index + 5'd1;
                FIRST_COLUMN: begin
                    left <= row == 0 ? 8'd0 : line_read_data;
                    above <= row == 0 ? 8'd0 : line_read_data;
                    above_left <= left_boundary;
                end
                NEIGHBOR: above_right <= last_column ? above :
                          row == 0 ? 8'd0 : line_read_data;
                INPUT_PIXEL: if (sample_valid) pixel <= sample;
                READ_CONTEXT: context_in <= contexts[context_address];
                DRAIN: if (flushed) eoi_second <= 0;
                EOI: if (byte_ready) eoi_second <= 1;
                default: ;
            endcase
            if (commit_pixel) begin
                left <= pixel;
                above_left <= above;
                above <= above_right;
                if (column == 0)
                    left_boundary <= above;
                if (last_column) begin
                    column <= 0;
                    row <= row + 16'd1;
                end else
                    column <= column + 16'd1;
                run_mode <= state == ENCODE_PIXEL && run_sample && run_equal && !last_column;
                if (state == RUN_INTERRUPT || last_column || run_segment_full)
                    run_length <= 0;
                else if (run_sample)
                    run_length <= run_length + 16'd1;
                if (state == RUN_INTERRUPT) begin
                    if (run_index != 0) run_index <= run_index - 5'd1;
                end else if (run_sample && run_segment_full && run_index != 31)
                    run_index <= run_index + 5'd1;
            end
        end
    end

    // Separate sequential memory writes keep the row and context tables
    // visible to generic memory inference.
    always_ff @(posedge clk) begin
        if (!rst && commit_pixel)
            line_pixels[COLUMN_BITS'(column)] <= pixel;
        if (!rst && (state == INITIALIZE || update_context))
            contexts[state == INITIALIZE ? init_index : context_address] <=
                state == INITIALIZE ? INITIAL_CONTEXT : context_out;
    end
endmodule
