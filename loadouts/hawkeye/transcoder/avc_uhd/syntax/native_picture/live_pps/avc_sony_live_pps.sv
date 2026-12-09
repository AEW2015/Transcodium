// Complete one Sony PPS from the header prefix and its original RBSP continuation.
// Publish the packed intra matrices only after all eight lists and trailing bits pass.
module avc_sony_live_pps (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic [7:0] pps_id,
    input logic [143:0] prefix,
    input logic [4:0] prefix_count,
    input logic prefix_last,
    input logic [7:0] scaling_start,
    input logic signed [6:0] first_chroma_offset,
    input logic data_valid, data_last, data_error,
    output logic data_ready,
    input logic [1:0] data_count,
    input logic [23:0] data,
    input logic [7:0] lookup_id,
    output logic lookup_valid,
    output logic signed [6:0] cb_offset, cr_offset,
    output logic [127:0] i16_weights, cb_weights, cr_weights,
    output logic [511:0] i8_weights,
    output logic weight_valid,
    output logic [7:0] observed_pps,
    output logic [2:0] weight_list,
    output logic [5:0] weight_index,
    output logic [7:0] weight_value,
    output logic done_valid, done_error,
    output logic signed [6:0] observed_cb_offset, observed_cr_offset,
    output logic [7:0] observed_scaling_start,
    output logic [10:0] observed_scaling_end
);
    typedef enum logic [3:0] {IDLE, RECEIVE, SCALING_START, SCALING, CR_PREFIX, CR_SUFFIX, STOP, PADDING, DROP} phase_t;
    phase_t phase;
    logic [7:0] rbsp [128];
    logic [7:0] count;
    logic [8:0] next_count;
    logic [10:0] cursor, end_bit;
    logic has_bit, bit_value, scale_ready, scale_done, scale_bit_ready;
    logic [2:0] scale_error;
    logic [2:0] zeros, suffix_remaining;
    logic [3:0] codeword;
    logic [4:0] next_word, code_num;
    logic signed [6:0] decoded_offset;
    logic [127:0] shadow_i16, shadow_cb, shadow_cr;
    logic [511:0] shadow_i8;
    logic [1:0] bank_valid;
    logic [895:0] banks [2];
    logic signed [6:0] cb_offsets [2], cr_offsets [2];

    assign start_ready = !reset && phase == IDLE && !done_valid;
    assign data_ready = !reset && (phase == RECEIVE || phase == DROP);
    assign next_count = {1'b0, count} + {7'b0, data_count};
    assign end_bit = {count, 3'b000};
    assign has_bit = cursor < end_bit;
    assign bit_value = rbsp[cursor[9:3]][3'd7 - cursor[2:0]];
    assign next_word = {codeword, bit_value};
    assign code_num = next_word - 5'd1;
    assign decoded_offset = code_num[0] ? $signed({3'b0, code_num[4:1]}) + 7'sd1 :
                                         -$signed({3'b0, code_num[4:1]});
    assign lookup_valid = lookup_id[7:1] == 7'd1 && bank_valid[lookup_id[0]];
    assign {i8_weights, cr_weights, cb_weights, i16_weights} = banks[lookup_id[0]];
    assign cb_offset = cb_offsets[lookup_id[0]];
    assign cr_offset = cr_offsets[lookup_id[0]];

    avc_pps_scaling_lists scaling (
        .clk, .rst(reset), .start_valid(phase == SCALING_START && has_bit), .start_ready(scale_ready),
        .bit_valid(phase == SCALING && has_bit), .bit_data(bit_value), .bit_last(cursor + 11'd1 == end_bit),
        .bit_ready(scale_bit_ready), .weight_valid, .weight_ready(1'b1), .weight_list,
        .weight_scan_index(), .weight_raster_index(weight_index), .weight_value,
        .result_valid(scale_done), .result_ready(1'b1), .result_error(scale_error), .result_bits_read()
    );

    task automatic finish(input logic error);
        phase <= IDLE;
        done_valid <= 1;
        done_error <= error;
        if (!error) begin
            bank_valid[observed_pps[0]] <= 1;
            banks[observed_pps[0]] <= {shadow_i8, shadow_cr, shadow_cb, shadow_i16};
            cb_offsets[observed_pps[0]] <= observed_cb_offset;
            cr_offsets[observed_pps[0]] <= observed_cr_offset;
        end
    endtask

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= IDLE;
            bank_valid <= 0;
            done_valid <= 0;
            done_error <= 0;
            count <= 0;
            cursor <= 0;
        end else begin
            done_valid <= 0;
            if (weight_valid) case (weight_list)
                0: shadow_i16[{weight_index[3:0], 3'b000}+:8] <= weight_value;
                1: shadow_cb[{weight_index[3:0], 3'b000}+:8] <= weight_value;
                2: shadow_cr[{weight_index[3:0], 3'b000}+:8] <= weight_value;
                6: shadow_i8[{weight_index, 3'b000}+:8] <= weight_value;
                default: ;
            endcase
            case (phase)
                IDLE: if (start_valid && start_ready) begin
                    observed_pps <= pps_id;
                    observed_cb_offset <= first_chroma_offset;
                    observed_scaling_start <= scaling_start;
                    count <= {3'b000, prefix_count};
                    cursor <= {3'b000, scaling_start};
                    if (pps_id[7:1] != 7'd1 || prefix_count > 18 ||
                        first_chroma_offset < -12 || first_chroma_offset > 12) begin
                        if (prefix_last) finish(1'b1);
                        else phase <= DROP;
                    end else begin
                        for (int i = 0; i < 18; ++i)
                            if (i < int'(prefix_count)) rbsp[i] <= prefix[8*(int'(prefix_count)-1-i)+:8];
                        phase <= prefix_last ? SCALING_START : RECEIVE;
                    end
                end
                RECEIVE: if (data_valid) begin
                    if (data_error) finish(1'b1);
                    else if (next_count > 128) begin
                        if (data_last) finish(1'b1);
                        else phase <= DROP;
                    end else begin
                        for (int i = 0; i < 3; ++i)
                            if (i < int'(data_count)) rbsp[int'(count)+i] <= data[8*i+:8];
                        count <= next_count[7:0];
                        if (data_last) phase <= SCALING_START;
                    end
                end
                DROP: if (data_valid && (data_last || data_error)) finish(1'b1);
                SCALING_START: if (scale_ready) begin
                    if (!has_bit) finish(1'b1);
                    else phase <= SCALING;
                end
                SCALING: begin
                    if (has_bit && scale_bit_ready) cursor <= cursor + 11'd1;
                    if (scale_done) begin
                        if (scale_error != 0) finish(1'b1);
                        else begin
                            observed_scaling_end <= cursor;
                            zeros <= 0;
                            phase <= CR_PREFIX;
                        end
                    end
                end
                CR_PREFIX: if (!has_bit) finish(1'b1);
                else begin
                    cursor <= cursor + 11'd1;
                    if (bit_value) begin
                        if (zeros == 0) begin
                            observed_cr_offset <= 0;
                            phase <= STOP;
                        end else begin
                            codeword <= 1;
                            suffix_remaining <= zeros;
                            phase <= CR_SUFFIX;
                        end
                    end else if (zeros == 4) finish(1'b1);
                    else zeros <= zeros + 1'b1;
                end
                CR_SUFFIX: if (!has_bit) finish(1'b1);
                else begin
                    cursor <= cursor + 11'd1;
                    codeword <= next_word[3:0];
                    suffix_remaining <= suffix_remaining - 1'b1;
                    if (suffix_remaining == 1) begin
                        if (decoded_offset < -12 || decoded_offset > 12) finish(1'b1);
                        else begin
                            observed_cr_offset <= decoded_offset;
                            phase <= STOP;
                        end
                    end
                end
                STOP: if (!has_bit || !bit_value || end_bit - cursor > 8) finish(1'b1);
                else begin
                    cursor <= cursor + 11'd1;
                    phase <= PADDING;
                end
                PADDING: if (!has_bit) finish(1'b0);
                else if (bit_value) finish(1'b1);
                else cursor <= cursor + 11'd1;
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
