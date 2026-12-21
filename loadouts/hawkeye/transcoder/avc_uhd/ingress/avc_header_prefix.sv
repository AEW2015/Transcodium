// High-profile SPS/PPS prefixes and slice headers through CABAC alignment.
// The Sony camera uses progressive, uncropped 8-bit 4:2:0 with POC type 0.
module avc_header_prefix (
    input  logic        clk, reset,
    input  logic        token_valid,
    output logic        token_ready,
    input  logic        nal_start, nal_end, framing_error,
    input  logic [7:0]  nal_header,
    input  logic [1:0]  rbsp_count,
    input  logic [23:0] rbsp_data,
    output logic        event_valid,
    input  logic        event_ready,
    output logic [2:0]  event_error,
    output logic [4:0]  event_nal_type,
    output logic [1:0]  event_nal_ref_idc,
    output logic [4:0]  event_sps_id,
    output logic [7:0]  event_pps_id,
    output logic [7:0]  event_profile, event_level,
    output logic [8:0]  event_width_mbs, event_height_mbs,
    output logic [4:0]  event_frame_num_bits, event_poc_bits,
    output logic [4:0]  event_max_refs,
    output logic        event_cabac, event_transform8x8, event_scaling_matrix,
    output logic [15:0] event_first_mb, event_frame_num, event_idr_id, event_poc_lsb,
    output logic [3:0]  event_slice_type,
    output logic signed [6:0] event_init_qp_minus26, event_slice_qp_delta,
    output logic [5:0]  event_slice_qp_y,
    output logic [1:0]  event_cabac_init_idc, event_deblock_idc,
    output logic        event_direct_spatial_mv,
    output logic [4:0]  event_refs_l0_minus1, event_refs_l1_minus1,
    output logic        event_no_output_prior, event_long_term_reference,
    output logic signed [3:0] event_alpha_offset_div2, event_beta_offset_div2,
    output logic [4:0]  event_cabac_start_byte, event_prefix_bytes,
    output logic [143:0] event_prefix,
    output logic        event_prefix_last,
    output logic        slice_data_valid,
    input  logic        slice_data_ready,
    output logic        slice_data_last, slice_data_error,
    output logic [1:0]  slice_data_count,
    output logic [23:0] slice_data
);
    localparam logic [2:0] BAD_FRAMING = 1, TRUNCATED = 2, UNSUPPORTED = 3,
                           MISSING_PARAMETER_SET = 4, BAD_SYNTAX = 5;

    typedef enum logic [2:0] {WAIT_NAL, CAPTURE, DECODE, REPORT, SKIP, FORWARD} phase_t;
    phase_t phase;
    typedef enum logic [5:0] {
        SPS_PROFILE, SPS_CONSTRAINTS, SPS_LEVEL, SPS_ID, SPS_CHROMA, SPS_DEPTH_Y,
        SPS_DEPTH_C, SPS_BYPASS, SPS_SCALING, SPS_FRAME_BITS, SPS_POC_TYPE,
        SPS_POC_BITS, SPS_REFS, SPS_GAPS, SPS_WIDTH, SPS_HEIGHT,
        SPS_PROGRESSIVE, SPS_DIRECT, SPS_CROP,
        PPS_ID, PPS_SPS, PPS_CABAC, PPS_BOTTOM, PPS_GROUPS, PPS_L0, PPS_L1,
        PPS_WEIGHTED, PPS_WEIGHTED_BI, PPS_QP, PPS_QS, PPS_CHROMA_QP,
        PPS_DEBLOCK, PPS_INTRA, PPS_REDUNDANT, PPS_TRANSFORM, PPS_SCALING,
        SLICE_FIRST_MB, SLICE_TYPE, SLICE_PPS, SLICE_FRAME, SLICE_IDR, SLICE_POC,
        SLICE_DIRECT, SLICE_OVERRIDE, SLICE_L0, SLICE_L1, SLICE_MOD_L0, SLICE_MOD_L1,
        SLICE_NO_OUTPUT, SLICE_LONG_TERM, SLICE_ADAPT, SLICE_CABAC_INIT,
        SLICE_QP, SLICE_DEBLOCK, SLICE_ALPHA, SLICE_BETA, SLICE_ALIGN
    } field_t;
    field_t field;

    logic [31:0] sps_present;
    logic [4:0] sps_frame_bits [0:31], sps_poc_bits [0:31];
    logic [255:0] pps_present;
    logic [4:0] pps_sps [0:255];
    logic signed [6:0] pps_init_qp_minus26 [0:255];
    logic [4:0] pps_refs_l0_minus1 [0:255], pps_refs_l1_minus1 [0:255];
    logic pps_deblock_present [0:255], deblock_present;

    // A 16-byte lookahead covers the profile's fixed and Golomb header fields.
    // Input tokens can cross the threshold by two bytes.
    logic [143:0] prefix;
    logic [4:0] prefix_bytes, next_prefix_bytes;
    logic [7:0] bit_index, next_bit_index, available_bits, bit_address;
    logic stop_after_report;
    logic [4:0] fixed_width, fixed_seen, leading_zeros, suffix_left;
    logic [16:0] word, next_word;
    logic [16:0] field_value;
    logic bit_value, field_done, golomb_too_long;
    logic is_slice, is_b, is_i;
    logic signed [17:0] signed_field_value, slice_qp_y;

    assign token_ready = !reset && (phase == WAIT_NAL || phase == CAPTURE || phase == SKIP ||
                                   (phase == FORWARD && slice_data_ready));
    assign event_valid = !reset && phase == REPORT;
    assign is_slice = event_nal_type == 1 || event_nal_type == 5;
    assign is_b = event_slice_type == 1 || event_slice_type == 6;
    assign is_i = event_slice_type == 2 || event_slice_type == 7;
    assign event_prefix = prefix;
    assign event_prefix_bytes = prefix_bytes;
    assign event_prefix_last = stop_after_report;
    assign slice_data_valid = !reset && phase == FORWARD && token_valid;
    assign slice_data_last = nal_end;
    assign slice_data_error = framing_error;
    assign slice_data_count = rbsp_count;
    assign slice_data = rbsp_data;
    assign next_prefix_bytes = prefix_bytes + {3'b000, rbsp_count};
    assign available_bits = {prefix_bytes, 3'b000};
    assign next_bit_index = bit_index + 1'b1;
    assign bit_address = available_bits - bit_index - 1'b1;
    assign bit_value = prefix[bit_address];
    assign next_word = (word << 1) | {16'd0, bit_value};
    assign field_done = fixed_width != 0 ? fixed_seen + 5'd1 == fixed_width :
                        (suffix_left == 1 || (suffix_left == 0 && bit_value && leading_zeros == 0));
    assign field_value = fixed_width != 0 ? next_word : next_word - 1'b1;
    assign signed_field_value = field_value[0] ? $signed({2'b00, field_value[16:1]}) + 18'sd1 :
                                                -$signed({2'b00, field_value[16:1]});
    assign slice_qp_y = 18'sd26 + 18'(event_init_qp_minus26) + signed_field_value;
    assign golomb_too_long = fixed_width == 0 && suffix_left == 0 && !bit_value && leading_zeros == 16;

    always_comb begin
        fixed_width = 0;
        case (field)
            SPS_PROFILE, SPS_CONSTRAINTS, SPS_LEVEL: fixed_width = 8;
            SPS_BYPASS, SPS_SCALING, SPS_GAPS, SPS_PROGRESSIVE, SPS_DIRECT, SPS_CROP,
            PPS_CABAC, PPS_BOTTOM, PPS_WEIGHTED, PPS_DEBLOCK, PPS_INTRA, PPS_REDUNDANT,
            PPS_TRANSFORM, PPS_SCALING, SLICE_DIRECT, SLICE_OVERRIDE, SLICE_MOD_L0,
            SLICE_MOD_L1, SLICE_NO_OUTPUT, SLICE_LONG_TERM, SLICE_ADAPT, SLICE_ALIGN: fixed_width = 1;
            PPS_WEIGHTED_BI: fixed_width = 2;
            SLICE_FRAME: fixed_width = event_frame_num_bits;
            SLICE_POC: fixed_width = event_poc_bits;
            default: ;
        endcase
    end

    task automatic clear_fields;
        event_error <= 0;
        event_sps_id <= 0;
        event_pps_id <= 0;
        event_profile <= 0;
        event_level <= 0;
        event_width_mbs <= 0;
        event_height_mbs <= 0;
        event_frame_num_bits <= 0;
        event_poc_bits <= 0;
        event_max_refs <= 0;
        event_cabac <= 0;
        event_transform8x8 <= 0;
        event_scaling_matrix <= 0;
        event_first_mb <= 0;
        event_frame_num <= 0;
        event_idr_id <= 0;
        event_poc_lsb <= 0;
        event_slice_type <= 0;
        event_init_qp_minus26 <= 0;
        event_slice_qp_delta <= 0;
        event_slice_qp_y <= 0;
        event_cabac_init_idc <= 0;
        event_deblock_idc <= 0;
        event_direct_spatial_mv <= 0;
        event_refs_l0_minus1 <= 0;
        event_refs_l1_minus1 <= 0;
        event_no_output_prior <= 0;
        event_long_term_reference <= 0;
        event_alpha_offset_div2 <= 0;
        event_beta_offset_div2 <= 0;
        event_cabac_start_byte <= 0;
        deblock_present <= 0;
    endtask

    task automatic report(input logic [2:0] cause);
        event_error <= cause;
        phase <= REPORT;
    endtask

    task automatic next_after_lists;
        if (event_nal_type == 5) field <= SLICE_NO_OUTPUT;
        else if (event_nal_ref_idc != 0) field <= SLICE_ADAPT;
        else field <= is_i ? SLICE_QP : SLICE_CABAC_INIT;
    endtask

    task automatic align_cabac;
        if (next_bit_index[2:0] != 0) begin
            field <= SLICE_ALIGN;
        end else if (available_bits - next_bit_index < 9) begin
            report(TRUNCATED);
        end else begin
            event_cabac_start_byte <= next_bit_index[7:3];
            report(0);
        end
    endtask

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= WAIT_NAL;
            field <= SPS_PROFILE;
            sps_present <= 0;
            pps_present <= 0;
            prefix <= 0;
            prefix_bytes <= 0;
            bit_index <= 0;
            stop_after_report <= 0;
            word <= 0;
            fixed_seen <= 0;
            leading_zeros <= 0;
            suffix_left <= 0;
            event_nal_type <= 0;
            event_nal_ref_idc <= 0;
            clear_fields();
        end else if (token_valid && token_ready) begin
            if (framing_error || (nal_start && nal_header[7])) begin
                clear_fields();
                event_nal_type <= 0;
                event_nal_ref_idc <= 0;
                stop_after_report <= nal_end || phase == WAIT_NAL;
                report(BAD_FRAMING);
            end else if (nal_start) begin
                clear_fields();
                event_nal_type <= nal_header[4:0];
                event_nal_ref_idc <= nal_header[6:5];
                prefix <= 0;
                prefix_bytes <= 0;
                case (nal_header[4:0])
                    7: begin field <= SPS_PROFILE; phase <= CAPTURE; end
                    8: begin field <= PPS_ID; phase <= CAPTURE; end
                    1, 5: begin field <= SLICE_FIRST_MB; phase <= CAPTURE; end
                    default: phase <= SKIP;
                endcase
            end else if (phase == CAPTURE) begin
                prefix_bytes <= next_prefix_bytes;
                case (rbsp_count)
                    1: prefix <= {prefix[135:0], rbsp_data[7:0]};
                    2: prefix <= {prefix[127:0], rbsp_data[7:0], rbsp_data[15:8]};
                    3: prefix <= {prefix[119:0], rbsp_data[7:0], rbsp_data[15:8], rbsp_data[23:16]};
                    default: ;
                endcase
                if (next_prefix_bytes >= 16 || nal_end) begin
                    bit_index <= 0;
                    word <= 0;
                    fixed_seen <= 0;
                    leading_zeros <= 0;
                    suffix_left <= 0;
                    stop_after_report <= nal_end;
                    phase <= DECODE;
                end
            end else if (nal_end) begin
                phase <= WAIT_NAL;
            end
        end else if (phase == DECODE) begin
            if (bit_index == available_bits) begin
                report(TRUNCATED);
            end else if (golomb_too_long) begin
                report(BAD_SYNTAX);
            end else begin
                bit_index <= next_bit_index;
                if (field_done) begin
                    word <= 0;
                    fixed_seen <= 0;
                    leading_zeros <= 0;
                    suffix_left <= 0;
                    field <= field_t'(6'(field) + 6'd1);
                    case (field)
                        SPS_PROFILE: begin
                            event_profile <= field_value[7:0];
                            if (field_value != 100) report(UNSUPPORTED);
                        end
                        SPS_CONSTRAINTS: if (field_value[1:0] != 0) report(BAD_SYNTAX);
                        SPS_LEVEL: event_level <= field_value[7:0];
                        SPS_ID: begin
                            event_sps_id <= field_value[4:0];
                            if (field_value > 31) report(BAD_SYNTAX);
                        end
                        SPS_CHROMA: if (field_value != 1) report(UNSUPPORTED);
                        SPS_DEPTH_Y, SPS_DEPTH_C, SPS_BYPASS, SPS_SCALING:
                            if (field_value != 0) report(UNSUPPORTED);
                        SPS_FRAME_BITS: begin
                            event_frame_num_bits <= field_value[4:0] + 5'd4;
                            if (field_value > 12) report(BAD_SYNTAX);
                        end
                        SPS_POC_TYPE: if (field_value != 0) report(UNSUPPORTED);
                        SPS_POC_BITS: begin
                            event_poc_bits <= field_value[4:0] + 5'd4;
                            if (field_value > 12) report(BAD_SYNTAX);
                        end
                        SPS_REFS: begin
                            event_max_refs <= field_value[4:0];
                            if (field_value > 16) report(BAD_SYNTAX);
                        end
                        SPS_WIDTH: begin
                            event_width_mbs <= field_value[8:0] + 9'd1;
                            if (field_value >= 511) report(UNSUPPORTED);
                        end
                        SPS_HEIGHT: begin
                            event_height_mbs <= field_value[8:0] + 9'd1;
                            if (field_value >= 511) report(UNSUPPORTED);
                        end
                        SPS_PROGRESSIVE: if (field_value != 1) report(UNSUPPORTED);
                        SPS_CROP: begin
                            if (field_value != 0) report(UNSUPPORTED);
                            else begin
                                sps_present[event_sps_id] <= 1;
                                sps_frame_bits[event_sps_id] <= event_frame_num_bits;
                                sps_poc_bits[event_sps_id] <= event_poc_bits;
                                report(0);
                            end
                        end
                        PPS_ID: begin
                            event_pps_id <= field_value[7:0];
                            if (field_value > 255) report(BAD_SYNTAX);
                        end
                        PPS_SPS: begin
                            event_sps_id <= field_value[4:0];
                            if (field_value > 31) report(BAD_SYNTAX);
                            else if (!sps_present[field_value[4:0]]) report(MISSING_PARAMETER_SET);
                        end
                        PPS_CABAC: begin
                            event_cabac <= field_value[0];
                            if (field_value != 1) report(UNSUPPORTED);
                        end
                        PPS_BOTTOM, PPS_GROUPS, PPS_WEIGHTED, PPS_WEIGHTED_BI, PPS_REDUNDANT:
                            if (field_value != 0) report(UNSUPPORTED);
                        PPS_L0: begin
                            event_refs_l0_minus1 <= field_value[4:0];
                            if (field_value > 31) report(BAD_SYNTAX);
                        end
                        PPS_L1: begin
                            event_refs_l1_minus1 <= field_value[4:0];
                            if (field_value > 31) report(BAD_SYNTAX);
                        end
                        PPS_QP: begin
                            event_init_qp_minus26 <= signed_field_value[6:0];
                            if (signed_field_value < -26 || signed_field_value > 25) report(BAD_SYNTAX);
                        end
                        PPS_DEBLOCK: deblock_present <= field_value[0];
                        PPS_TRANSFORM: event_transform8x8 <= field_value[0];
                        PPS_SCALING: begin
                            event_scaling_matrix <= field_value[0];
                            pps_present[event_pps_id] <= 1;
                            pps_sps[event_pps_id] <= event_sps_id;
                            pps_init_qp_minus26[event_pps_id] <= event_init_qp_minus26;
                            pps_refs_l0_minus1[event_pps_id] <= event_refs_l0_minus1;
                            pps_refs_l1_minus1[event_pps_id] <= event_refs_l1_minus1;
                            pps_deblock_present[event_pps_id] <= deblock_present;
                            report(0);
                        end
                        SLICE_FIRST_MB: begin
                            event_first_mb <= field_value[15:0];
                            if (field_value > 65535) report(UNSUPPORTED);
                        end
                        SLICE_TYPE: begin
                            event_slice_type <= field_value[3:0];
                            if (field_value > 9) report(BAD_SYNTAX);
                            else if (field_value inside {3, 4, 8, 9}) report(UNSUPPORTED);
                            else if (event_nal_type == 5 && !(field_value inside {2, 7})) report(BAD_SYNTAX);
                        end
                        SLICE_PPS: begin
                            event_pps_id <= field_value[7:0];
                            event_sps_id <= pps_sps[field_value[7:0]];
                            event_frame_num_bits <= sps_frame_bits[pps_sps[field_value[7:0]]];
                            event_poc_bits <= sps_poc_bits[pps_sps[field_value[7:0]]];
                            event_init_qp_minus26 <= pps_init_qp_minus26[field_value[7:0]];
                            event_refs_l0_minus1 <= pps_refs_l0_minus1[field_value[7:0]];
                            event_refs_l1_minus1 <= pps_refs_l1_minus1[field_value[7:0]];
                            deblock_present <= pps_deblock_present[field_value[7:0]];
                            if (field_value > 255) report(BAD_SYNTAX);
                            else if (!pps_present[field_value[7:0]]) report(MISSING_PARAMETER_SET);
                        end
                        SLICE_FRAME: begin
                            event_frame_num <= field_value[15:0];
                            if (event_nal_type != 5) field <= SLICE_POC;
                        end
                        SLICE_IDR: begin
                            event_idr_id <= field_value[15:0];
                            if (field_value > 65535) report(BAD_SYNTAX);
                        end
                        SLICE_POC: begin
                            event_poc_lsb <= field_value[15:0];
                            if (is_i) next_after_lists();
                            else field <= is_b ? SLICE_DIRECT : SLICE_OVERRIDE;
                        end
                        SLICE_DIRECT: event_direct_spatial_mv <= field_value[0];
                        SLICE_OVERRIDE: if (field_value == 0) field <= SLICE_MOD_L0;
                        SLICE_L0: begin
                            event_refs_l0_minus1 <= field_value[4:0];
                            if (field_value > 31) report(BAD_SYNTAX);
                            else if (!is_b) field <= SLICE_MOD_L0;
                        end
                        SLICE_L1: begin
                            event_refs_l1_minus1 <= field_value[4:0];
                            if (field_value > 31) report(BAD_SYNTAX);
                        end
                        SLICE_MOD_L0: begin
                            if (field_value != 0) report(UNSUPPORTED);
                            else if (!is_b) next_after_lists();
                        end
                        SLICE_MOD_L1: begin
                            if (field_value != 0) report(UNSUPPORTED);
                            else next_after_lists();
                        end
                        SLICE_NO_OUTPUT: event_no_output_prior <= field_value[0];
                        SLICE_LONG_TERM: begin
                            event_long_term_reference <= field_value[0];
                            field <= SLICE_QP;
                        end
                        SLICE_ADAPT: begin
                            if (field_value != 0) report(UNSUPPORTED);
                            else field <= is_i ? SLICE_QP : SLICE_CABAC_INIT;
                        end
                        SLICE_CABAC_INIT: begin
                            event_cabac_init_idc <= field_value[1:0];
                            if (field_value > 2) report(BAD_SYNTAX);
                        end
                        SLICE_QP: begin
                            event_slice_qp_delta <= signed_field_value[6:0];
                            event_slice_qp_y <= slice_qp_y[5:0];
                            if (slice_qp_y < 0 || slice_qp_y > 51) report(BAD_SYNTAX);
                            else if (!deblock_present) align_cabac();
                        end
                        SLICE_DEBLOCK: begin
                            event_deblock_idc <= field_value[1:0];
                            if (field_value > 2) report(BAD_SYNTAX);
                            else if (field_value == 1) align_cabac();
                        end
                        SLICE_ALPHA: begin
                            event_alpha_offset_div2 <= signed_field_value[3:0];
                            if (signed_field_value < -6 || signed_field_value > 6) report(BAD_SYNTAX);
                        end
                        SLICE_BETA: begin
                            event_beta_offset_div2 <= signed_field_value[3:0];
                            if (signed_field_value < -6 || signed_field_value > 6) report(BAD_SYNTAX);
                            else align_cabac();
                        end
                        SLICE_ALIGN: begin
                            if (field_value != 1) report(BAD_SYNTAX);
                            else align_cabac();
                        end
                        default: ;
                    endcase
                end else if (fixed_width != 0) begin
                    fixed_seen <= fixed_seen + 1'b1;
                    word <= next_word;
                end else if (suffix_left != 0) begin
                    suffix_left <= suffix_left - 1'b1;
                    word <= next_word;
                end else if (bit_value) begin
                    suffix_left <= leading_zeros;
                    word <= 1;
                end else begin
                    leading_zeros <= leading_zeros + 1'b1;
                end
            end
        end else if (phase == REPORT && event_ready) begin
            if (stop_after_report) phase <= WAIT_NAL;
            else if (is_slice && event_error == 0) phase <= FORWARD;
            else phase <= SKIP;
        end
    end
endmodule
