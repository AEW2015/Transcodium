// Fixed-QP Main intra 4x4 diagonal scan, with sign hiding disabled.
// The caller emits the coded-block flag before passing a nonempty TU.
module p4v2_hevc_residual_4x4_bins #(
    parameter bit PACKED_BYPASS = 1'b0, parameter bit PREISSUE_X = 1'b0
) (
    input  logic clk, reset,
    input  logic block_valid, chroma,
    input  logic [255:0] levels,
    output logic block_ready,
    output logic bin_valid, bin_bypass, bin_value,
    output logic [5:0] bin_context,
    input  logic bin_ready
);
    localparam logic [3:0] Diagonal [16] = '{0,4,1,8,5,2,12,9,6,3,13,10,7,14,11,15};
    localparam logic [3:0] ScanSignificance [16] = '{0,2,1,6,3,4,7,6,4,5,7,8,5,8,8,8};
    localparam logic [5:0] LastX = 7, LastY = 13, Significant = 19, Greater1 = 37, Greater2 = 45;
    typedef enum logic [3:0] {
        IDLE, PREPARE_BLOCK, LAST_X, LAST_Y, SIGNIFICANT, GREATER_ONE, GREATER_TWO,
        SIGNS, LEVEL_PREPARE, LEVEL_PREFIX, LEVEL_SUFFIX
    } state_t;
    state_t state;
    logic [15:0][15:0] scan_magnitudes;
    logic [15:0] scan_nonzero, scan_negative;
    logic chroma_q, any_coeff;
    logic [3:0] last_index, position, last_position, entry, scan, first_greater;
    logic [1:0] coordinate, coordinate_bin, greater_context;
    // Keep the sign cursor independent of the magnitude selector so
    // that sign transmission can cover the initial Rice preparation.
    logic [3:0] sign_entry;
    logic [4:0] count;
    logic found_greater, last_greater_flag;
    logic [15:0] magnitude [16];
    logic [15:0] signs;
    logic [15:0] required_levels, pending_levels;
    logic [3:0] first_required, first_pending;
    logic [2:0] rice;
    logic [1:0] threshold;
    logic [15:0] selected_level, prepared_remainder, prepared_escape, suffix;
    logic [2:0] prepared_rice;
    logic prepared_large, first_prefix, first_prefix_bit, second_prefix_bit, has_suffix;
    logic [4:0] prefix, suffix_bits, next_prefix, next_suffix_bits;
    logic [15:0] next_suffix;
    logic advance, pair_bypass, second_bypass;

    function automatic logic [15:0] absolute_level(input logic signed [15:0] value);
        return value[15] ? -$unsigned(value) : $unsigned(value);
    endfunction

    always_comb begin
        last_index = 0;
        any_coeff = 0;
        for (int index = 0; index < 16; index++) begin
            if (scan_nonzero[index]) begin
                last_index = 4'(index);
                any_coeff = 1;
            end
        end
    end
    assign last_position = Diagonal[last_index];
    // Diagonal indices 0, 1, 3 and 6 have X=0. Decode the first X bin
    // in parallel with the magnitude mux and hold it under backpressure.
    wire first_x = (|scan_nonzero[15:7]) ||
                   (!scan_nonzero[6] && ((|scan_nonzero[5:4]) ||
                                         (!scan_nonzero[3] && scan_nonzero[2])));
    // X > 1 iff the final diagonal index is 5, 8, 9, or 11..15.
    // At X=0 a non-origin coefficient implies Y > 0.
    wire second_x = (|scan_nonzero[15:11]) ||
                    (!scan_nonzero[10] && ((|scan_nonzero[9:8]) ||
                                           (!scan_nonzero[7] && !scan_nonzero[6] && scan_nonzero[5])));
    wire non_origin = |scan_nonzero[15:1];
    assign coordinate = state == LAST_X ? position[1:0] : position[3:2];
    assign last_greater_flag = entry == 7 || {1'b0, entry} + 5'd1 == count;
    assign threshold = found_greater && entry == first_greater ? 2'd3 : entry < 8 ? 2'd2 : 2'd1;
    assign selected_level = magnitude[entry];
    assign has_suffix = first_prefix ? next_suffix_bits != 0 : suffix_bits != 0;

    // Magnitudes and signs are private until the count built for the current
    // block makes them observable. Reset may coincide with a discarded write.
    always_ff @(posedge clk) begin
        if (state == PREPARE_BLOCK) begin
            magnitude[0] <= scan_magnitudes[last_index];
            signs[0] <= scan_negative[last_index];
        end else if (state == SIGNIFICANT && bin_ready && scan_nonzero[scan]) begin
            magnitude[count[3:0]] <= scan_magnitudes[scan];
            signs[count[3:0]] <= scan_negative[scan];
        end
    end

    // The first unary bin only tests whether the quotient is nonzero.
    // Publish it from a register while finishing the suffix and prefix count.
    always_ff @(posedge clk) begin
        if (state == SIGNS || state == LEVEL_PREPARE) begin
            prepared_remainder <= selected_level - {14'b0, threshold};
            prepared_escape <= selected_level - ({14'b0, threshold} + (16'd2 << rice));
            prepared_rice <= rice;
            prepared_large <= selected_level >= ({14'b0, threshold} + (16'd3 << rice));
            first_prefix_bit <= selected_level >= ({14'b0, threshold} + (16'd1 << rice));
            second_prefix_bit <= selected_level >= ({14'b0, threshold} + (16'd2 << rice));
        end
    end

    // Skip levels whose magnitude is already known from the greater flags.
    always_comb begin
        first_required = 0;
        first_pending = 0;
        for (int index = 15; index >= 0; index--) begin
            required_levels[index] = index < int'(count) &&
                magnitude[index] >= (found_greater && index == int'(first_greater) ? 16'd3 :
                                     index < 8 ? 16'd2 : 16'd1);
            if (required_levels[index]) first_required = 4'(index);
            if (pending_levels[index]) first_pending = 4'(index);
        end
    end

    always_comb begin
        next_suffix = prepared_remainder;
        next_suffix_bits = {2'b0, prepared_rice};
        next_prefix = 5'(prepared_remainder >> prepared_rice);
        if (prepared_large) begin
            // Remove the known leading one without a carry chain.
            for (int bit_index = 0; bit_index < 16; bit_index++)
                if (prepared_escape[bit_index]) next_suffix_bits = 5'(bit_index);
            next_suffix = prepared_escape & ~(16'd1 << next_suffix_bits);
            next_prefix = 5'd3 + next_suffix_bits - {2'b0, prepared_rice};
        end
    end

    // Bypass bins leave CABAC contexts unchanged. Carry a second bit in
    // the otherwise unused bypass context field. Its validity is bit zero.
    always_comb begin
        pair_bypass = 0;
        second_bypass = 0;
        if (PACKED_BYPASS) begin
            case (state)
                SIGNS: begin
                    pair_bypass = {1'b0, sign_entry} + 5'd1 < count;
                    second_bypass = signs[sign_entry + 1'b1];
                end
                LEVEL_PREFIX: begin
                    pair_bypass = first_prefix ? first_prefix_bit : prefix != 0;
                    second_bypass = first_prefix ? second_prefix_bit : prefix > 1;
                end
                LEVEL_SUFFIX: begin
                    pair_bypass = suffix_bits > 1;
                    second_bypass = suffix[4'(suffix_bits - 5'd2)];
                end
                default: begin end
            endcase
        end
    end

    assign block_ready = !reset && state == IDLE;
    assign advance = bin_valid && bin_ready;

    always_comb begin
        bin_valid = !reset;
        bin_bypass = 0;
        bin_context = 0;
        bin_value = 0;
        case (state)
            PREPARE_BLOCK: begin
                bin_valid = !reset && any_coeff;
                if (PREISSUE_X) begin
                    bin_context = (first_x ? LastX + 6'd1 : LastY) + (chroma_q ? 6'd3 : 6'd0);
                    bin_value = first_x ? second_x : non_origin;
                end else begin
                    bin_context = LastX + (chroma_q ? 6'd3 : 6'd0);
                    bin_value = first_x;
                end
            end
            LAST_X, LAST_Y: begin
                bin_context = (state == LAST_X ? LastX : LastY) +
                              (chroma_q ? 6'd3 : 6'd0) + {4'b0, coordinate_bin};
                bin_value = coordinate_bin < coordinate;
            end
            SIGNIFICANT: begin
                bin_context = Significant + (chroma_q ? 6'd9 : 6'd0) + {2'b0, ScanSignificance[scan]};
                bin_value = scan_nonzero[scan];
            end
            GREATER_ONE: begin
                bin_context = Greater1 + (chroma_q ? 6'd4 : 6'd0) + {4'b0, greater_context};
                bin_value = magnitude[entry] > 1;
            end
            GREATER_TWO: begin
                bin_context = Greater2 + {5'b0, chroma_q};
                bin_value = magnitude[first_greater] > 2;
            end
            SIGNS: begin
                bin_bypass = 1;
                bin_value = signs[sign_entry];
            end
            LEVEL_PREFIX: begin
                bin_bypass = 1;
                bin_value = first_prefix ? first_prefix_bit : prefix != 0;
            end
            LEVEL_SUFFIX: begin
                bin_bypass = 1;
                bin_value = suffix[4'(suffix_bits - 1'b1)];
            end
            default: bin_valid = 0;
        endcase
        if (bin_bypass && pair_bypass)
            bin_context = {4'b0, second_bypass, 1'b1};
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
        end else begin
            case (state)
                IDLE: if (block_valid) begin
                    for (int index = 0; index < 16; index++) begin
                        scan_magnitudes[index] <= absolute_level($signed(levels[16 * Diagonal[index] +: 16]));
                        scan_nonzero[index] <= |levels[16 * Diagonal[index] +: 16];
                        scan_negative[index] <= levels[16 * Diagonal[index] + 15];
                    end
                    chroma_q <= chroma;
                    state <= PREPARE_BLOCK;
                end
                PREPARE_BLOCK: if (!any_coeff || advance) begin
`ifndef SYNTHESIS
                    assert(first_x == (|last_position[1:0]));
                    assert(second_x == last_position[1]);
                    assert(non_origin == (|last_position));
`endif
                    position <= last_position;
                    scan <= last_index - 1'b1;
                    coordinate_bin <= PREISSUE_X ? {second_x, !first_x && non_origin} :
                                                   {1'b0, first_x};
                    count <= 1;
                    entry <= 0;
                    greater_context <= 1;
                    found_greater <= 0;
                    if (!any_coeff) state <= IDLE;
                    else if (PREISSUE_X)
                        state <= second_x ? LAST_X : non_origin ? LAST_Y : GREATER_ONE;
                    else state <= first_x ? LAST_X : LAST_Y;
                end
                LAST_X, LAST_Y: if (advance) begin
                    if (coordinate_bin == coordinate || coordinate_bin == 2) begin
                        coordinate_bin <= 0;
                        if (state == LAST_X) state <= LAST_Y;
                        else state <= scan == 15 ? GREATER_ONE : SIGNIFICANT;
                    end else coordinate_bin <= coordinate_bin + 1'b1;
                end
                SIGNIFICANT: if (advance) begin
                    if (bin_value) begin
                        count <= count + 1'b1;
                    end
                    if (scan == 0) state <= GREATER_ONE;
                    else scan <= scan - 1'b1;
                end
                GREATER_ONE: if (advance) begin
                    if (bin_value) begin
                        greater_context <= 0;
                        if (!found_greater) first_greater <= entry;
                        found_greater <= 1;
                    end else if (greater_context == 1 || greater_context == 2)
                        greater_context <= greater_context + 1'b1;
                    if (last_greater_flag) begin
                        // With no >1 among entries 0..7, the first remaining
                        // level is index 8, if present. GREATER_TWO replaces
                        // this selection after the final greater flag settles.
                        entry <= 8;
                        sign_entry <= 0;
                        rice <= 0;
                        state <= found_greater || bin_value ? GREATER_TWO : SIGNS;
                    end else entry <= entry + 1'b1;
                end
                GREATER_TWO: if (advance) begin
                    entry <= first_required;
                    state <= SIGNS;
                end
                SIGNS: if (advance) begin
`ifndef SYNTHESIS
                    if (|required_levels) assert(entry == first_required && rice == 0);
`endif
                    if ({1'b0, sign_entry} + (pair_bypass ? 5'd2 : 5'd1) == count) begin
                        pending_levels <= required_levels & ~(16'd1 << entry);
                        first_prefix <= 1;
                        if (selected_level > 3) rice <= 1;
                        state <= |required_levels ? LEVEL_PREFIX : IDLE;
                    end else sign_entry <= sign_entry + (pair_bypass ? 4'd2 : 4'd1);
                end
                LEVEL_PREPARE: begin
                    first_prefix <= 1;
                    pending_levels[entry] <= 0;
                    if (magnitude[entry] > (16'd3 << rice) && rice < 4) rice <= rice + 1'b1;
                    state <= LEVEL_PREFIX;
                end
                LEVEL_PREFIX, LEVEL_SUFFIX: begin
                    if (state == LEVEL_PREFIX && first_prefix) begin
                        first_prefix <= 0;
                        prefix <= next_prefix - (advance ?
                            ({4'b0, first_prefix_bit} + {4'b0, pair_bypass && second_bypass}) : 5'd0);
                        suffix <= next_suffix;
                        suffix_bits <= next_suffix_bits;
                    end
                    if (advance) begin
                        if (state == LEVEL_PREFIX && (pair_bypass ? second_bypass : bin_value)) begin
                            if (!first_prefix) prefix <= prefix - (pair_bypass ? 5'd2 : 5'd1);
                        end else if (state == LEVEL_PREFIX && has_suffix) state <= LEVEL_SUFFIX;
                        else if (state == LEVEL_SUFFIX && suffix_bits > (pair_bypass ? 5'd2 : 5'd1))
                            suffix_bits <= suffix_bits - (pair_bypass ? 5'd2 : 5'd1);
                        else begin
                            entry <= first_pending;
                            state <= |pending_levels ? LEVEL_PREPARE : IDLE;
                        end
                    end
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
