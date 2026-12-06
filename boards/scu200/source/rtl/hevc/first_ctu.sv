`timescale 1ns/1ps
// Observe the first split_cu_flag and P-slice prediction mode from bytes of an IDR or TRAIL_R VCL NAL. Build-time
// contract: Main 8-bit, CTU > minimum CU, SAO/deblock disabled, PPS zero,
// no PPS extras, extension, picture output flag, or slice chroma offsets.
module hevc_first_ctu #(
    parameter int INIT_QP = 26,
    parameter int POC_BITS = 8,
    parameter int ZERO_INTRA_CTUS = 0,
    parameter int SKIP_P_COLUMNS = 0,
    parameter int HALF_ROW_COLUMNS = 0,
    parameter bit ALLOW_LUMA_DC = 0,
    parameter bit WALK_SPLIT_INTRA = 0,
    parameter int SPLIT_INTRA_COLUMNS = 1
) (
    input  logic clk, reset,
    input  logic in_valid,
    output logic in_ready,
    input  logic [7:0] in_data,
    input  logic [5:0] in_nal_type,
    input  logic in_first, in_last,
    output logic result_valid,
    input  logic result_ready,
    output logic [5:0] slice_qp,
    output logic split_cu_flag, first_cu_skip, first_cu_intra,
    output logic [10:0] first_ref_distance, last_used_ref_distance,
    output logic merge_index, zero_mv_candidate, zero_intra_ctu,
    output logic skip_picture,
    output logic [POC_BITS-1:0] picture_poc,
    output logic signed [15:0] intra_dc_level,
    output logic intra_leaf_valid,
    input  logic intra_leaf_ready,
    output logic [1:0] intra_leaf_index,
    output logic [15:0] intra_leaf_ctu,
    output logic [15:0] intra_leaf_ctu_x, intra_leaf_ctu_y,
    output logic intra_leaf_dc_mode,
    output logic split_intra_picture,
    output logic malformed
);
    typedef enum logic [4:0] {
        FIND, EXP_PREFIX, EXP_SUFFIX, POC_SKIP, SPS_RPS_FLAG, REFERENCE_USED,
        REF_OVERRIDE, ALIGN_ONE, ALIGN_ZERO, CABAC_START, SELECT_CONTEXT, HOLD_CONTEXT, START_TREE, GET_SPLIT, START_SKIP, GET_SKIP, START_MODE, GET_MODE, START_MERGE, GET_MERGE, INTRA_CMD, INTRA_BIN, P_END_CMD, P_END_BIN, INTRA_LEAF, RESULT, DRAIN
    } state_t;
    state_t state, command_state;
    typedef enum logic [4:0] {
        INTRA_SPLIT, PREV_LUMA, MPM_FIRST, CHROMA_MODE, CBF_CB, CBF_CR, CBF_Y, END_SLICE,
        LAST_DC_X, LAST_DC_Y, DC_GT1, DC_GT2, DC_SIGN, DC_PREFIX, DC_SUFFIX, INTRA_PART, MPM_SECOND
    } intra_step_t;
    intra_step_t intra_step;
    typedef enum logic [2:0] {NEGATIVE_COUNT, POSITIVE_COUNT, DELTA_POC, MERGE_COUNT, QP} exp_field_t;
    exp_field_t exp_field;
    logic is_inter;
    logic [4:0] skip_bits;
    logic [3:0] references_left;
    logic [10:0] rps_distance;
    logic unique_reference, two_merge_candidates;
    logic [7:0] bits;
    logic [3:0] available;
    logic last_byte;
    logic [2:0] leading, suffix_left;
    logic [6:0] suffix_value;
    logic first_bin_ready, first_bin_valid, bit_ready, range_error;
    logic first_bin, mps, mps_q, bin_active, cmd_active, result_active;
    logic [7:0] init_value;
    logic [5:0] probability, probability_q, updated_probability;
    logic updated_mps;
    logic [6:0] intra_ctx [0:11];
    logic [11:0] intra_ctx_valid;
    logic [3:0] intra_ctx_index;
    logic [15:0] intra_ctu_index;
    logic intra_second_child, intra_partial, p_second_child, p_partial;
    logic intra_ctx_used, intra_bypass;
    logic spatial_walk, allow_dc_here;
    localparam int MODE_COUNT = WALK_SPLIT_INTRA ? 2*SPLIT_INTRA_COLUMNS : 2;
    localparam int MODE_ADDR_BITS = $clog2(MODE_COUNT);
    localparam int SPATIAL_COLUMN_BITS = SPLIT_INTRA_COLUMNS > 1 ? $clog2(SPLIT_INTRA_COLUMNS) : 1;
    logic [MODE_ADDR_BITS-1:0] mode_column;
    logic [SPATIAL_COLUMN_BITS-1:0] spatial_column;
    logic [15:0] spatial_row;
    logic spatial_has_above, interior_split;
    logic [3:0] spatial_split_context;
    logic upper_modes [0:MODE_COUNT-1], lower_modes [0:MODE_COUNT-1];
    logic mode_left, mode_above;
    logic [6:0] p_ctx [0:4];
    logic [4:0] p_ctx_valid;
    logic [2:0] p_ctx_index;
    logic [15:0] p_ctu_index, p_column;
    logic p_above, p_regular;
    logic [15:0] dc_abs, rice_suffix;
    logic dc_negative;
    logic [4:0] rice_prefix, rice_bits_left;
    logic [1:0] command_mode;
    logic consume_bit;
    logic [7:0] ue_value;

    assign in_ready = !reset && available == 0 && state != RESULT && state != CABAC_START;
    assign result_valid = !reset && state == RESULT;
    assign intra_leaf_valid = !reset && state == INTRA_LEAF;
    assign intra_leaf_ctu = intra_ctu_index;
    assign intra_leaf_ctu_x = 16'(spatial_column);
    assign intra_leaf_ctu_y = spatial_row;
    assign mode_column = MODE_ADDR_BITS'({spatial_column,intra_leaf_index[0]});
    assign mode_left = mode_column == 0 ? 1'b1 : intra_leaf_index[1] ?
                       lower_modes[mode_column-1'b1] : upper_modes[mode_column-1'b1];
    assign mode_above = intra_leaf_index[1] ? upper_modes[mode_column] : 1'b1;
    assign interior_split = spatial_column != 0 && spatial_has_above;
    assign spatial_split_context = interior_split ? 4'd11 : 4'd10;
    assign allow_dc_here = ALLOW_LUMA_DC && (spatial_walk || intra_ctu_index == 0);
    assign ue_value = ((8'd1 << leading) - 1'b1) + {suffix_value, bits[7]};
    assign cmd_active = state == START_TREE || state == START_SKIP || state == START_MODE ||
                        state == START_MERGE || state == INTRA_CMD || state == P_END_CMD;
    assign result_active = state == GET_SPLIT || state == GET_SKIP || state == GET_MODE ||
                           state == GET_MERGE || state == INTRA_BIN || state == P_END_BIN;
    assign bin_active = cmd_active || result_active;
    assign intra_bypass = intra_step == MPM_FIRST || intra_step == MPM_SECOND || intra_step == DC_SIGN ||
                          intra_step == DC_PREFIX || intra_step == DC_SUFFIX;
    assign command_mode = state == INTRA_CMD && intra_bypass ? 2'd1 :
                          state == P_END_CMD || (state == INTRA_CMD && intra_step == END_SLICE) ? 2'd2 : 2'd0;
    // The full-picture P subset qualifies every earlier CTU as unsplit and
    // skipped, so left/above availability also tells us their skip flags.
    assign p_ctx_index = command_state == START_SKIP ?
                         3'd1 + {2'b0, (p_column != 0 || p_second_child)} + {2'b0, p_above} :
                         command_state == START_MERGE ? 3'd4 : 3'd0;
    assign p_regular = SKIP_P_COLUMNS != 0 && is_inter &&
                       (command_state == START_TREE || command_state == START_SKIP ||
                        command_state == START_MERGE);
    always_comb begin
        case (intra_step)
            PREV_LUMA: intra_ctx_index = 1;
            CHROMA_MODE: intra_ctx_index = 2;
            CBF_CB, CBF_CR: intra_ctx_index = 3;
            CBF_Y: intra_ctx_index = 4;
            INTRA_PART: intra_ctx_index = 5;
            LAST_DC_X: intra_ctx_index = 6;
            LAST_DC_Y: intra_ctx_index = 7;
            DC_GT1: intra_ctx_index = 8;
            DC_GT2: intra_ctx_index = 9;
            default: intra_ctx_index = 0;
        endcase
    end
    assign intra_ctx_used = (!intra_bypass && intra_step < END_SLICE) || intra_step == INTRA_PART ||
                           (spatial_walk && intra_step >= LAST_DC_X && intra_step <= DC_GT2);
    assign intra_partial = HALF_ROW_COLUMNS != 0 &&
                           intra_ctu_index >= 16'(ZERO_INTRA_CTUS-HALF_ROW_COLUMNS);
    assign p_partial = HALF_ROW_COLUMNS != 0 &&
                       p_ctu_index >= 16'(ZERO_INTRA_CTUS-HALF_ROW_COLUMNS);
    assign consume_bit = available != 0 &&
        ((state == EXP_PREFIX || state == EXP_SUFFIX || state == POC_SKIP || state == SPS_RPS_FLAG ||
          state == REFERENCE_USED || state == REF_OVERRIDE || state == ALIGN_ONE || state == ALIGN_ZERO) ||
         (bin_active && bit_ready));

    hevc_context_init init (.init_value, .slice_qp_y(slice_qp), .probability, .mps);
    hevc_cabac decode (
        .clk, .reset, .start(state == CABAC_START),
        .bit_data(bits[7]), .bit_valid(available != 0 && bin_active),
        .bit_ready, .cmd_valid(cmd_active), .cmd_ready(first_bin_ready),
        .cmd_mode(command_mode), .cmd_probability(probability_q), .cmd_mps(mps_q), .bin_valid(first_bin_valid),
        .bin_ready(result_active), .bin_data(first_bin), .bin_probability(updated_probability), .bin_mps(updated_mps),
        .error(range_error)
    );

    task automatic reject_header;
        malformed <= 1;
        available <= 0;
        state <= last_byte ? FIND : DRAIN;
    endtask

    task automatic next_exp(input exp_field_t field_id);
        exp_field <= field_id;
        leading <= 0;
        suffix_value <= 0;
        state <= EXP_PREFIX;
    endtask

    task automatic setup_context(input state_t for_command);
        command_state <= for_command;
        state <= SELECT_CONTEXT;
    endtask

    task automatic finish_p_cu;
        // A bottom CTU splits implicitly into two top 16x16 CUs. The
        // terminating bin follows the second child just as for a full CTU.
        if (p_partial && !p_second_child) begin
            p_second_child <= 1;
            setup_context(START_SKIP);
        end else
            state <= P_END_CMD;
    endtask

    task automatic finish_intra_cu;
        if (spatial_walk)
            state <= INTRA_LEAF;
        else
            intra_step <= END_SLICE;
    endtask

    task automatic select_spatial_mpm(input logic second_mode);
        logic dc_selected;
        // Earlier accepted children have only planar or DC mode. If the
        // two neighbors agree, their first two candidates are planar/DC.
        dc_selected = mode_left == mode_above ? second_mode : second_mode ? mode_above : mode_left;
        intra_leaf_dc_mode <= dc_selected;
        if (intra_leaf_index[1])
            lower_modes[mode_column] <= dc_selected;
        else
            upper_modes[mode_column] <= dc_selected;
        intra_step <= CHROMA_MODE;
    endtask

    task automatic decode_exp(input logic [7:0] code);
        int qp_delta, qp;
        case (exp_field)
            NEGATIVE_COUNT: begin
                if (code < 1 || code > 8)
                    reject_header();
                else begin
                    references_left <= code[3:0];
                    next_exp(POSITIVE_COUNT);
                end
            end
            POSITIVE_COUNT: begin
                if (code != 0) reject_header();
                else next_exp(DELTA_POC);
            end
            DELTA_POC: begin
                rps_distance <= rps_distance + {3'b0, code} + 1'b1;
                state <= REFERENCE_USED;
            end
            MERGE_COUNT: begin
                if (code > 4) reject_header();
                else begin
                    zero_mv_candidate <= code >= 3;
                    two_merge_candidates <= code == 3;
                    next_exp(QP);
                end
            end
            QP: begin
                qp_delta = code[0] ? ((int'(code) + 1) >>> 1) : -(int'(code) >>> 1);
                qp = INIT_QP + qp_delta;
                if (qp < 0 || qp > 51)
                    reject_header();
                else begin
                    slice_qp <= 6'(qp);
                    state <= ALIGN_ONE;
                end
            end
            default: reject_header();
        endcase
    endtask

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= FIND;
            available <= 0;
            malformed <= 0;
            last_byte <= 0;
        end else begin
            if (in_valid && in_ready) begin
                last_byte <= in_last;
                case (state)
                    FIND: if (in_first) begin
                        first_ref_distance <= 0;
                        last_used_ref_distance <= 0;
                        rps_distance <= 0;
                        merge_index <= 0;
                        zero_mv_candidate <= 0;
                        zero_intra_ctu <= 0;
                        skip_picture <= 0;
                        picture_poc <= 0;
                        p_ctx_valid <= 0;
                        p_ctu_index <= 0;
                        p_column <= 0;
                        p_above <= 0;
                        p_second_child <= 0;
                        intra_dc_level <= 0;
                        spatial_walk <= 0;
                        spatial_column <= 0;
                        spatial_row <= 0;
                        spatial_has_above <= 0;
                        intra_leaf_index <= 0;
                        split_intra_picture <= 0;
                        intra_ctu_index <= 0;
                        intra_second_child <= 0;
                        intra_ctx_valid <= 0;
                        unique_reference <= 0;
                        if (in_nal_type == 19 || in_nal_type == 20) begin
                            // first_slice=1, no_output=any, pps_id=ue(0), type=ue(2).
                            if (in_last || {in_data[7], in_data[5:2]} != 5'b11011) begin
                                malformed <= 1;
                                state <= in_last ? FIND : DRAIN;
                            end else begin
                                is_inter <= 0;
                                bits <= {in_data[1:0], 6'b0};
                                available <= 2;
                                next_exp(QP);
                            end
                        end else if (in_nal_type == 1) begin
                            // first_slice=1, pps_id=ue(0), slice_type=ue(1).
                            if (in_last || in_data[7:3] != 5'b11010) begin
                                malformed <= 1;
                                state <= in_last ? FIND : DRAIN;
                            end else begin
                                is_inter <= 1;
                                bits <= {in_data[2:0], 5'b0};
                                available <= 3;
                                skip_bits <= 5'(POC_BITS);
                                state <= POC_SKIP;
                            end
                        end
                    end
                    DRAIN: if (in_last) state <= FIND;
                    default: begin
                        bits <= in_data;
                        available <= 8;
                    end
                endcase
            end else if (consume_bit) begin
                available <= available - 1'b1;
                bits <= {bits[6:0], 1'b0};
                case (state)
                    EXP_PREFIX: begin
                        if (bits[7]) begin
                            if (leading == 0)
                                decode_exp(0);
                            else begin
                                suffix_left <= leading;
                                state <= EXP_SUFFIX;
                            end
                        end else if (leading < 6)
                            leading <= leading + 1'b1;
                        else begin
                            malformed <= 1;
                            available <= 0;
                            state <= last_byte ? FIND : DRAIN;
                        end
                    end
                    EXP_SUFFIX: begin
                        suffix_value <= {suffix_value[5:0], bits[7]};
                        suffix_left <= suffix_left - 1'b1;
                        if (suffix_left == 1)
                            decode_exp(ue_value);
                    end
                    POC_SKIP: begin
                        picture_poc <= (picture_poc << 1) | POC_BITS'(bits[7]);
                        skip_bits <= skip_bits - 1'b1;
                        if (skip_bits == 1) state <= SPS_RPS_FLAG;
                    end
                    SPS_RPS_FLAG: begin
                        if (bits[7]) reject_header();
                        else next_exp(NEGATIVE_COUNT);
                    end
                    REFERENCE_USED: begin
                        references_left <= references_left - 1'b1;
                        if (bits[7]) last_used_ref_distance <= rps_distance;
                        if (bits[7] && !unique_reference) begin
                            first_ref_distance <= rps_distance;
                            unique_reference <= 1;
                        end
                        if (references_left == 1) state <= REF_OVERRIDE;
                        else next_exp(DELTA_POC);
                    end
                    REF_OVERRIDE: begin
                        if (bits[7]) reject_header();
                        else next_exp(MERGE_COUNT);
                    end
                    ALIGN_ONE, ALIGN_ZERO: begin
                        if (bits[7] != (state == ALIGN_ONE)) begin
                            malformed <= 1;
                            available <= 0;
                            state <= last_byte ? FIND : DRAIN;
                        end else
                            state <= available == 1 ? CABAC_START : ALIGN_ZERO;
                    end
                    default: ;
                endcase
            end
            if (state == CABAC_START) setup_context(START_TREE);
            if (state == SELECT_CONTEXT) begin
                case (command_state)
                    START_SKIP: begin
                        case (p_regular ? p_ctx_index : 3'd1)
                            3'd2: init_value <= 8'd185;
                            3'd3: init_value <= 8'd201;
                            default: init_value <= 8'd197;
                        endcase
                    end
                    START_MODE: init_value <= 8'd149;
                    START_MERGE: init_value <= 8'd122;
                    INTRA_CMD: case (intra_step)
                        PREV_LUMA: init_value <= 8'd184;
                        CHROMA_MODE: init_value <= 8'd63;
                        CBF_CB, CBF_CR: init_value <= 8'd94;
                        INTRA_SPLIT: init_value <= 8'd139;
                        INTRA_PART: init_value <= 8'd184;
                        CBF_Y: init_value <= 8'd141;
                        LAST_DC_X, LAST_DC_Y: init_value <= spatial_walk ? 8'd125 : 8'd111;
                        DC_GT1: init_value <= 8'd92;
                        DC_GT2: init_value <= 8'd138;
                        default: init_value <= 8'd154;
                    endcase
                    default: init_value <= is_inter ? 8'd107 : !spatial_walk ? 8'd139 :
                                                          interior_split ? 8'd157 : 8'd141;
                endcase
                state <= HOLD_CONTEXT;
            end
            if (state == HOLD_CONTEXT) begin
                {probability_q, mps_q} <= p_regular && p_ctx_valid[p_ctx_index] ?
                                         p_ctx[p_ctx_index] :
                                         command_state == START_TREE && spatial_walk &&
                                         intra_ctx_valid[spatial_split_context] ?
                                         intra_ctx[spatial_split_context] :
                                         command_state == INTRA_CMD && intra_ctx_used &&
                                         intra_ctx_valid[intra_ctx_index] ?
                                         intra_ctx[intra_ctx_index] : {probability, mps};
                state <= command_state;
            end
            if (state == START_TREE && first_bin_ready) state <= GET_SPLIT;
            if (state == START_SKIP && first_bin_ready) state <= GET_SKIP;
            if (state == START_MODE && first_bin_ready) state <= GET_MODE;
            if (state == START_MERGE && first_bin_ready) state <= GET_MERGE;
            if (state == INTRA_CMD && first_bin_ready) state <= INTRA_BIN;
            if (state == P_END_CMD && first_bin_ready) state <= P_END_BIN;
            if (result_active && first_bin_valid) begin
                if (p_regular && state != P_END_BIN) begin
                    p_ctx[p_ctx_index] <= {updated_probability, updated_mps};
                    p_ctx_valid[p_ctx_index] <= 1;
                end
                case (state)
                    GET_SPLIT: begin
                        split_cu_flag <= first_bin;
                        first_cu_skip <= 0;
                        first_cu_intra <= !is_inter;
                        if (p_regular && (first_bin || first_ref_distance != 1 || !zero_mv_candidate)) begin
                            available <= 0;
                            state <= RESULT;
                        end else if (is_inter)
                            setup_context(START_SKIP);
                        else if (WALK_SPLIT_INTRA && ZERO_INTRA_CTUS != 0 && first_bin) begin
                            // Every earlier root split. At later roots the
                            // available left and above depths choose context.
                            if (spatial_walk) begin
                                intra_ctx[spatial_split_context] <= {updated_probability, updated_mps};
                                intra_ctx_valid[spatial_split_context] <= 1;
                            end
                            spatial_walk <= 1;
                            intra_leaf_index <= 0;
                            intra_step <= INTRA_PART;
                            setup_context(INTRA_CMD);
                        end else if (ZERO_INTRA_CTUS != 0 && !spatial_walk && !first_bin) begin
                            intra_ctx[0] <= {updated_probability, updated_mps};
                            intra_ctx_valid[0] <= 1;
                            intra_step <= PREV_LUMA;
                            setup_context(INTRA_CMD);
                        end else begin
                            available <= 0;
                            state <= RESULT;
                        end
                    end
                    GET_SKIP: begin
                        first_cu_skip <= first_bin;
                        if (p_regular && !first_bin) begin
                            available <= 0;
                            state <= RESULT;
                        end else if (!first_bin)
                            setup_context(START_MODE);
                        else if (two_merge_candidates)
                            setup_context(START_MERGE);
                        else if (p_regular)
                            finish_p_cu();
                        else begin
                            available <= 0;
                            state <= RESULT;
                        end
                    end
                    GET_MODE: begin
                        first_cu_intra <= first_bin;
                        available <= 0;
                        state <= RESULT;
                    end
                    GET_MERGE: begin
                        merge_index <= first_bin;
                        if (p_regular && !first_bin)
                            finish_p_cu();
                        else begin
                            available <= 0;
                            state <= RESULT;
                        end
                    end
                    P_END_BIN: begin
                        if (first_bin || p_ctu_index == 16'(ZERO_INTRA_CTUS-1)) begin
                            skip_picture <= first_bin && p_ctu_index == 16'(ZERO_INTRA_CTUS-1);
                            available <= 0;
                            state <= RESULT;
                        end else begin
                            p_ctu_index <= p_ctu_index + 1'b1;
                            p_second_child <= 0;
                            if (p_column == 16'(SKIP_P_COLUMNS-1)) begin
                                p_column <= 0;
                                p_above <= 1;
                            end else
                                p_column <= p_column + 1'b1;
                            if (HALF_ROW_COLUMNS != 0 &&
                                p_ctu_index + 16'd1 >= 16'(ZERO_INTRA_CTUS-HALF_ROW_COLUMNS))
                                setup_context(START_SKIP);
                            else
                                setup_context(START_TREE);
                        end
                    end
                    INTRA_BIN: begin
                        if (intra_ctx_used) begin
                            intra_ctx[intra_ctx_index] <= {updated_probability, updated_mps};
                            intra_ctx_valid[intra_ctx_index] <= 1;
                        end
                        setup_context(INTRA_CMD);
                        case (intra_step)
                            // Prior CTUs also used planar, so both available
                            // and default neighbor pairs give planar MPM 0.
                            INTRA_SPLIT: intra_step <= PREV_LUMA;
                            INTRA_PART: intra_step <= PREV_LUMA;
                            PREV_LUMA: intra_step <= MPM_FIRST;
                            MPM_FIRST: begin
                                if (!spatial_walk)
                                    intra_step <= CHROMA_MODE;
                                else if (first_bin)
                                    intra_step <= MPM_SECOND;
                                else
                                    select_spatial_mpm(0);
                            end
                            MPM_SECOND: select_spatial_mpm(1);
                            CHROMA_MODE: intra_step <= CBF_CB;
                            CBF_CB: intra_step <= CBF_CR;
                            CBF_CR: intra_step <= CBF_Y;
                            CBF_Y: begin
                                if (!spatial_walk && intra_partial && !intra_second_child) begin
                                    intra_step <= INTRA_PART;
                                    intra_second_child <= 1;
                                end else if (allow_dc_here && first_bin)
                                    intra_step <= LAST_DC_X;
                                else
                                    finish_intra_cu();
                            end
                            END_SLICE: begin
                                intra_ctu_index <= intra_ctu_index + 1'b1;
                                intra_second_child <= 0;
                                if (HALF_ROW_COLUMNS != 0 &&
                                    intra_ctu_index + 16'd1 >= 16'(ZERO_INTRA_CTUS-HALF_ROW_COLUMNS))
                                    intra_step <= INTRA_PART;
                                else
                                    intra_step <= INTRA_SPLIT;
                                if (first_bin || intra_ctu_index == 16'(ZERO_INTRA_CTUS-1)) begin
                                    zero_intra_ctu <= !spatial_walk && first_bin &&
                                                      intra_ctu_index == 16'(ZERO_INTRA_CTUS-1);
                                    split_intra_picture <= spatial_walk && first_bin &&
                                                           intra_ctu_index == 16'(ZERO_INTRA_CTUS-1);
                                    available <= 0;
                                    state <= RESULT;
                                end else if (spatial_walk) begin
                                    if (spatial_column == SPATIAL_COLUMN_BITS'(SPLIT_INTRA_COLUMNS-1)) begin
                                        spatial_column <= 0;
                                        spatial_row <= spatial_row + 1'b1;
                                        spatial_has_above <= 1;
                                    end else
                                        spatial_column <= spatial_column + 1'b1;
                                    if (HALF_ROW_COLUMNS != 0 &&
                                        intra_ctu_index + 16'd1 >= 16'(ZERO_INTRA_CTUS-HALF_ROW_COLUMNS)) begin
                                        // The clipped 32x16 root splits implicitly.
                                        intra_leaf_index <= 0;
                                        intra_step <= INTRA_PART;
                                        setup_context(INTRA_CMD);
                                    end else
                                        setup_context(START_TREE);
                                end
                            end
                            LAST_DC_X: intra_step <= LAST_DC_Y;
                            LAST_DC_Y: intra_step <= DC_GT1;
                            DC_GT1: begin
                                dc_abs <= 1;
                                intra_step <= first_bin ? DC_GT2 : DC_SIGN;
                            end
                            DC_GT2: begin
                                dc_abs <= first_bin ? 16'd3 : 16'd2;
                                intra_step <= DC_SIGN;
                            end
                            DC_SIGN: begin
                                dc_negative <= first_bin;
                                rice_prefix <= 0;
                                rice_suffix <= 0;
                                if (dc_abs == 3)
                                    intra_step <= DC_PREFIX;
                                else begin
                                    intra_dc_level <= first_bin ? -$signed(dc_abs) : $signed(dc_abs);
                                    finish_intra_cu();
                                end
                            end
                            DC_PREFIX: begin
                                if (first_bin) begin
                                    if (rice_prefix == 16) begin
                                        available <= 0;
                                        state <= RESULT;
                                    end else rice_prefix <= rice_prefix + 1'b1;
                                end else if (rice_prefix <= 3) begin
                                    if (rice_prefix == 3)
                                        intra_dc_level <= dc_negative ? -16'sd6 : 16'sd6;
                                    else
                                        intra_dc_level <= dc_negative ? -$signed(16'd3 + {11'b0, rice_prefix}) :
                                                                        $signed(16'd3 + {11'b0, rice_prefix});
                                    finish_intra_cu();
                                end else begin
                                    rice_bits_left <= rice_prefix - 5'd3;
                                    dc_abs <= (16'd1 << (rice_prefix - 5'd3)) + 16'd5;
                                    intra_step <= DC_SUFFIX;
                                end
                            end
                            DC_SUFFIX: begin
                                rice_suffix <= {rice_suffix[14:0], first_bin};
                                rice_bits_left <= rice_bits_left - 1'b1;
                                if (rice_bits_left == 1) begin
                                    intra_dc_level <= dc_negative ? -$signed(dc_abs + {rice_suffix[14:0], first_bin}) :
                                                                    $signed(dc_abs + {rice_suffix[14:0], first_bin});
                                    finish_intra_cu();
                                end
                            end
                            default: ;
                        endcase
                        if ((intra_step < END_SLICE && intra_step != CBF_Y &&
                             !(spatial_walk && intra_step == MPM_FIRST) &&
                             first_bin != (intra_step == PREV_LUMA)) ||
                            (intra_step == MPM_SECOND && first_bin) ||
                            ((intra_step == LAST_DC_X || intra_step == LAST_DC_Y) && first_bin) ||
                            (intra_step == INTRA_PART && !first_bin) ||
                            (intra_step == CBF_Y && first_bin && !allow_dc_here)) begin
                            available <= 0;
                            state <= RESULT;
                        end
                    end
                    default: state <= RESULT;
                endcase
            end else if (bin_active && range_error) begin
                reject_header();
            end
            if (intra_leaf_valid && intra_leaf_ready) begin
                intra_dc_level <= 0;
                if (intra_leaf_index == 3 || (intra_partial && intra_leaf_index == 1))
                    intra_step <= END_SLICE;
                else begin
                    intra_leaf_index <= intra_leaf_index + 1'b1;
                    intra_step <= INTRA_PART;
                end
                setup_context(INTRA_CMD);
            end
            if (state == RESULT && result_ready) state <= last_byte ? FIND : DRAIN;
            if (last_byte && available == 0 &&
                (state == EXP_PREFIX || state == EXP_SUFFIX || state == POC_SKIP || state == SPS_RPS_FLAG ||
                 state == REFERENCE_USED || state == REF_OVERRIDE || state == ALIGN_ONE || state == ALIGN_ZERO ||
                 (state == START_TREE && !first_bin_ready) ||
                 ((cmd_active || result_active) && !first_bin_valid && bit_ready))) begin
                state <= FIND;
                malformed <= 1;
            end
        end
    end
endmodule
