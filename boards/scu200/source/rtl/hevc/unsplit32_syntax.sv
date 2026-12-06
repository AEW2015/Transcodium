`timescale 1ns/1ps
// Experimental parser for one restricted 64x64 IDR slice.
module hevc_unsplit32_syntax #(
    parameter bit ALLOW_MIXED = 0,
    parameter bit ALLOW_CHROMA_DC = 0,
    parameter bit FIRST_CTU_AC = 0,
    parameter bit AC_FIRST_ONLY = 1,
    parameter bit ALLOW_ANGULAR = 0,
    parameter int FIRST_ROOTS = 1,
    parameter int ROOT_COLUMNS = 2,
    parameter int ROOT_ROWS = 2,
    parameter bit ROOT_BOTTOM_HALF = 0,
    parameter bit DESCRIBE_TUS = 0,
    parameter bit PRELOAD_RESIDUAL_CONTEXTS = 0,
    parameter bit PRELOAD_SYNTAX_CONTEXTS = 0,
    parameter bit PREPARE_RESIDUAL_GROUP_CONTEXTS = 0
) (
    input logic clk, reset,
    input logic in_valid, in_first, in_last,
    output logic in_ready,
    input logic [7:0] in_data,
    output logic cu_valid,
    input logic cu_ready,
    output logic [1:0] cu_index,
    output logic [15:0] ctu_column, ctu_row,
    output logic [12:0] cu_x, cu_y,
    output logic cu_split,
    output logic [1:0] leaf_index,
    output logic cu_dc_prediction,
    output logic [5:0] cu_luma_mode, cu_chroma_mode,
    output logic signed [15:0] cu_dc_level,
    output logic signed [15:0] cu_cb_dc, cu_cr_dc,
    output logic [5:0] slice_qp,
    output logic coeff_valid,
    input logic coeff_ready,
    output logic [1:0] coeff_component,
    output logic [2:0] coeff_log2_size,
    output logic [4:0] coeff_x, coeff_y,
    output logic signed [15:0] coeff_level,
    output logic coeff_tu_done,
    output logic tu_valid, tu_coded,
    input logic tu_ready,
    output logic [1:0] tu_component,
    output logic [2:0] tu_log2_size,
    output logic [12:0] tu_x, tu_y,
    output logic [5:0] tu_mode,
    output logic result_valid, result_supported,
    input logic result_ready,
    output logic malformed
);
    typedef enum logic [3:0] {IDLE, HEADER, QP_PREFIX, QP_SUFFIX, ALIGN_ONE, ALIGN_ZERO,
                              START, ISSUE, RESPONSE, CU, RESULT, DRAIN, AC_START, AC_ACTIVE, AC_DESCRIPTOR} state_t;
    typedef enum logic [4:0] {SPLIT, PREV, CHROMA, CB, CR, Y, LAST_X, LAST_Y, GT1, GT2,
                              MPM_FIRST, MPM_SECOND, SIGN, PREFIX, SUFFIX, END_CTU, PART,
                              REM_LUMA, CHROMA_EXPLICIT} step_t;
    localparam logic [7:0] HEADER_FIXED = 8'b10101100;
    localparam logic [7:0] CONTEXT_INIT [0:18] = '{139,184,63,94,94,141,111,111,92,138,
                                                 141,157,184,125,125,108,108,179,152};

    state_t state;
    step_t step;
    logic [7:0] bits;
    logic [3:0] remaining;
    logic last_byte;
    logic [2:0] header_index;
    logic [3:0] prefix, suffix_left;
    logic [6:0] suffix, suffix_next, qp_code;
    logic signed [8:0] qp_decoded;

    logic [18:0] initialized;
    logic [6:0] contexts [0:18];
    logic [4:0] context_id;
    logic [5:0] initial_probability, probability, updated_probability;
    logic initial_mps, mps, updated_mps;
    logic [1:0] command_mode;
    logic bit_ready, command_ready, bin_valid, bin_data, cabac_error;
    logic seed_busy, seed_write;
    logic [4:0] seed_write_index;
    logic [6:0] seed_write_value;
    wire update_context = state == RESPONSE && bin_valid && command_mode == 0;

    logic [15:0] abs_level, coeff_suffix, coeff_suffix_next;
    logic [3:0] rice_prefix, rice_left;
    logic negative;
    logic consume_header, consume_cabac;
    logic [1:0] split_context;
    logic last_root_split;
    logic [ROOT_COLUMNS-1:0] root_split_above;
    logic [15:0] root_index;
    logic [5:0] upper_left, upper_right, left_top, left_bottom;
    logic [5:0] left_mode, above_mode;
    logic [5:0] candidate0, candidate1, candidate2;
    logic [5:0] candidate_lower_q, candidate_middle_q, candidate_upper_q;
    logic [4:0] mode_suffix, mode_suffix_next;
    logic [2:0] mode_remaining;
    logic last_leaf, bottom_half, implicit_root_split;
    logic y_coded, cb_coded, cr_coded;
    logic [1:0] component;
    logic ac_cmd_valid, ac_bypass, ac_bin_ready, ac_start_ready, ac_finished, ac_error, ac_active;
    logic [5:0] ac_probability;
    logic ac_mps;

    assign split_context = {1'b0,ctu_column != 0 && last_root_split} +
                           {1'b0,ctu_row != 0 && root_split_above[ctu_column]};
    assign cu_index = root_index[1:0];
    assign cu_x = {ctu_column[7:0],leaf_index[0],4'b0};
    assign cu_y = {ctu_row[7:0],leaf_index[1],4'b0};
    // MPM does not use the above CTU across a root-row boundary.
    // The two left slots retain the most recent mode in each 16px half.
    assign left_mode = ctu_column == 0 && !leaf_index[0] ? 6'd1 :
                       leaf_index[1] ? left_bottom : left_top;
    assign above_mode = leaf_index[1] ? (leaf_index[0] ? upper_right : upper_left) : 6'd1;
    assign cu_dc_prediction = cu_luma_mode == 1;
    assign mode_suffix_next = {mode_suffix[3:0],bin_data};
    assign bottom_half = ROOT_BOTTOM_HALF && ctu_row == 16'(ROOT_ROWS-1);
    assign implicit_root_split = state == ISSUE && step == SPLIT && bottom_half;
    assign last_leaf = !cu_split || leaf_index == (bottom_half ? 2'd1 : 2'd3);
    assign tu_valid = !reset && DESCRIBE_TUS && state == AC_DESCRIPTOR;
    assign tu_component = component;
    assign tu_log2_size = 3'd5 - 3'(cu_split) - 3'(component != 0);
    assign tu_coded = component == 0 ? y_coded : component == 1 ? cb_coded : cr_coded;
    assign tu_x = component == 0 ? cu_x : cu_x >> 1;
    assign tu_y = component == 0 ? cu_y : cu_y >> 1;
    assign tu_mode = component == 0 ? cu_luma_mode : cu_chroma_mode;

    always_comb begin
        if (left_mode == above_mode) begin
            if (left_mode <= 1) begin
                candidate0 = 0;
                candidate1 = 1;
                candidate2 = 26;
            end else begin
                candidate0 = left_mode;
                candidate1 = 6'd2 + 6'(5'(left_mode - 6'd3));
                candidate2 = 6'd2 + 6'(5'(left_mode - 6'd1));
            end
        end else begin
            candidate0 = left_mode;
            candidate1 = above_mode;
            candidate2 = left_mode != 0 && above_mode != 0 ? 6'd0 :
                         left_mode != 1 && above_mode != 1 ? 6'd1 : 6'd26;
        end
    end

    function automatic logic [17:0] sort_luma_candidates(input logic [5:0] first, second, third);
        logic [5:0] lower, middle, upper, swap;
        {lower,middle,upper} = {first,second,third};
        if (lower > middle) begin
            swap = lower;
            lower = middle;
            middle = swap;
        end
        if (middle > upper) begin
            swap = middle;
            middle = upper;
            upper = swap;
        end
        if (lower > middle) begin
            swap = lower;
            lower = middle;
            middle = swap;
        end
        return {lower,middle,upper};
    endfunction

    // The current CU's neighbors are fixed by PREV issue. Capture before
    // the PREV response chooses MPM or the five remainder bypass bins.
    always_ff @(posedge clk) begin
        if (!reset && state == ISSUE && step == PREV)
            {candidate_lower_q,candidate_middle_q,candidate_upper_q} <=
                sort_luma_candidates(candidate0,candidate1,candidate2);
    end

    function automatic logic [5:0] remap_luma(input logic [4:0] remainder);
        logic [5:0] decoded;
        decoded = 6'(remainder);
        decoded += 6'(decoded >= candidate_lower_q);
        decoded += 6'(decoded >= candidate_middle_q);
        decoded += 6'(decoded >= candidate_upper_q);
        return decoded;
    endfunction

    function automatic logic [5:0] explicit_chroma(input logic [1:0] index);
        logic [5:0] mode;
        case (index)
            0: mode = 0;
            1: mode = 26;
            2: mode = 10;
            default: mode = 1;
        endcase
        return mode == cu_luma_mode ? 6'd34 : mode;
    endfunction
    always_comb begin
        case (step)
            SPLIT: context_id = split_context == 0 ? 0 : 5'd9 + 5'(split_context);
            CR: context_id = 5'(CB);
            LAST_X: context_id = component != 0 ? 5'd15 : cu_split ? 5'd13 : 5'(LAST_X);
            LAST_Y: context_id = component != 0 ? 5'd16 : cu_split ? 5'd14 : 5'(LAST_Y);
            GT1: context_id = component != 0 ? 5'd17 : 5'(GT1);
            GT2: context_id = component != 0 ? 5'd18 : 5'(GT2);
            PART: context_id = 5'd12;
            default: context_id = step <= GT2 ? 5'(step) : 5'd0;
        endcase
    end
    assign command_mode = step == END_CTU ? 2'd2 :
                          (step >= MPM_FIRST && step <= SUFFIX ||
                           step == REM_LUMA || step == CHROMA_EXPLICIT) ? 2'd1 : 2'd0;
    assign {probability, mps} = PRELOAD_SYNTAX_CONTEXTS || initialized[context_id] ? contexts[context_id] :
                                {initial_probability, initial_mps};
    assign in_ready = !reset && (state == IDLE || state == DRAIN ||
                      (remaining == 0 && !last_byte && state != RESULT && state != CU));
    assign cu_valid = !reset && state == CU;
    assign result_valid = !reset && state == RESULT;
    assign consume_header = state >= HEADER && state <= ALIGN_ZERO;
    assign ac_active = FIRST_CTU_AC && state == AC_ACTIVE;
    assign consume_cabac = state == ISSUE || state == RESPONSE || ac_active;
    assign suffix_next = {suffix[5:0],bits[7]};
    assign qp_code = (7'd1 << prefix) - 1'b1 + suffix_next;
    assign qp_decoded = 9'sd26 + (qp_code[0] ? $signed({2'b0,qp_code[6:1]}) + 9'sd1 :
                                                               -$signed({3'b0,qp_code[6:1]}));
    assign coeff_suffix_next = {coeff_suffix[14:0],bin_data};

    if (PRELOAD_SYNTAX_CONTEXTS) begin : preload
        logic [4:0] seed_index;
        assign {initial_probability,initial_mps} = '0;
        hevc_context_preload #(.CONTEXTS(19)) seed (
            .clk, .reset, .slice_start(state == START), .slice_qp,
            .init_index(seed_index), .init_value(CONTEXT_INIT[seed_index]),
            .busy(seed_busy), .write_valid(seed_write),
            .write_index(seed_write_index), .write_value(seed_write_value)
        );
    end else begin : lazy_init
        assign {seed_busy,seed_write,seed_write_index,seed_write_value} = '0;
        hevc_context_init context_init (
            .init_value(CONTEXT_INIT[context_id]), .slice_qp_y(slice_qp),
            .probability(initial_probability), .mps(initial_mps)
        );
    end

    always_ff @(posedge clk) begin
        if (!reset && (seed_write || update_context))
            contexts[seed_write ? seed_write_index : context_id] <=
                seed_write ? seed_write_value : {updated_probability,updated_mps};
    end

    hevc_cabac cabac (
        .clk, .reset, .start(state == START), .bit_valid(remaining != 0 && consume_cabac),
        .bit_data(bits[7]), .bit_ready,
        .cmd_valid(ac_active ? ac_cmd_valid : state == ISSUE && !implicit_root_split && !seed_busy),
        .cmd_ready(command_ready), .cmd_mode(ac_active ? {1'b0,ac_bypass} : command_mode),
        .cmd_probability(ac_active ? ac_probability : probability), .cmd_mps(ac_active ? ac_mps : mps),
        .bin_valid, .bin_ready(ac_active ? ac_bin_ready : state == RESPONSE), .bin_data,
        .bin_probability(updated_probability),
        .bin_mps(updated_mps), .error(cabac_error)
    );

    if (FIRST_CTU_AC) begin : first_ctu_coefficients
        hevc_residual_diag #(.PRELOAD_CONTEXTS(PRELOAD_RESIDUAL_CONTEXTS),
                             .PREPARE_GROUP_CONTEXTS(PREPARE_RESIDUAL_GROUP_CONTEXTS)) residual (
            .clk, .reset, .slice_start(state == START), .start_valid(state == AC_START),
            .start_ready(ac_start_ready), .slice_qp, .start_component(component),
            .start_log2_size(tu_log2_size),
            .cmd_valid(ac_cmd_valid), .cmd_bypass(ac_bypass), .cmd_ready(command_ready && ac_active),
            .cmd_probability(ac_probability), .cmd_mps(ac_mps),
            .bin_valid(bin_valid && ac_active), .bin_data, .bin_ready(ac_bin_ready),
            .bin_probability(updated_probability), .bin_mps(updated_mps),
            .coeff_valid, .coeff_ready, .component(coeff_component), .log2_size(coeff_log2_size),
            .coeff_x, .coeff_y, .coeff_level, .done(ac_finished), .error(ac_error)
        );
    end else begin : dc_only
        assign {ac_cmd_valid,ac_bypass,ac_bin_ready,ac_start_ready,ac_finished,ac_error,ac_probability,ac_mps} = '0;
        assign {coeff_valid,coeff_component,coeff_log2_size,coeff_x,coeff_y,coeff_level} = '0;
    end
    assign coeff_tu_done = ac_finished;

    task automatic reject(input logic syntax_error);
        result_supported <= 0;
        malformed <= syntax_error;
        state <= RESULT;
    endtask

    task automatic open_root(input logic split);
        cu_split <= split;
        leaf_index <= 0;
        last_root_split <= split;
        root_split_above[ctu_column] <= split;
        step <= split ? PART : PREV;
    endtask

    task automatic finish_ac_tu;
        if (DESCRIBE_TUS && component != 2) begin
            component <= component + 1'b1;
            state <= AC_DESCRIPTOR;
        end else if (component == 0 && cb_coded) begin
            component <= 1;
            state <= AC_START;
        end else if (component != 2 && cr_coded) begin
            component <= 2;
            state <= AC_START;
        end else
            state <= CU;
    endtask

    task automatic accept_level(input logic [15:0] magnitude, input logic sign);
        logic signed [15:0] level;
        level = sign ? -$signed(magnitude) : $signed(magnitude);
        case (component)
            0: cu_dc_level <= level;
            1: cu_cb_dc <= level;
            2: cu_cr_dc <= level;
            default: ;
        endcase
        if (component == 0 && cb_coded) begin
            component <= 1;
            step <= LAST_X;
        end else if (component != 2 && cr_coded) begin
            component <= 2;
            step <= LAST_X;
        end else
            state <= CU;
    endtask

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            remaining <= 0;
            last_byte <= 0;
            malformed <= 0;
            result_supported <= 0;
        end else begin
            if (in_valid && in_ready) begin
                last_byte <= in_last;
                if (state == IDLE && in_first) begin
                    header_index <= 0;
                    prefix <= 0;
                    suffix <= 0;
                    if (!PRELOAD_SYNTAX_CONTEXTS) initialized <= 0;
                    root_index <= 0;
                    ctu_column <= 0;
                    ctu_row <= 0;
                    cu_split <= 0;
                    leaf_index <= 0;
                    root_split_above <= 0;
                    last_root_split <= 0;
                    left_top <= 6'd1;
                    left_bottom <= 6'd1;
                    upper_left <= 6'd1;
                    upper_right <= 6'd1;
                    cu_dc_level <= 0;
                    malformed <= 0;
                    state <= HEADER;
                end
                if (state != DRAIN) begin
                    bits <= in_data;
                    remaining <= 8;
                end else if (in_last)
                    state <= IDLE;
            end
            if (remaining != 0 && (consume_header || (consume_cabac && bit_ready))) begin
                bits <= {bits[6:0],1'b0};
                remaining <= remaining - 1'b1;
                case (state)
                    HEADER: begin
                        if (header_index != 1 && bits[7] != HEADER_FIXED[7-header_index])
                            reject(1);
                        else if (header_index == 5)
                            state <= QP_PREFIX;
                        else
                            header_index <= header_index + 1'b1;
                    end
                    QP_PREFIX: begin
                        if (bits[7] && prefix == 0) begin
                            slice_qp <= 26;
                            state <= ALIGN_ONE;
                        end else if (bits[7]) begin
                            suffix_left <= prefix;
                            state <= QP_SUFFIX;
                        end else if (prefix == 5)
                            reject(1);
                        else
                            prefix <= prefix + 1'b1;
                    end
                    QP_SUFFIX: begin
                        suffix <= suffix_next;
                        suffix_left <= suffix_left - 1'b1;
                        if (suffix_left == 1) begin
                            if (qp_decoded < 0 || qp_decoded > 51)
                                reject(1);
                            else begin
                                slice_qp <= qp_decoded[5:0];
                                state <= ALIGN_ONE;
                            end
                        end
                    end
                    ALIGN_ONE, ALIGN_ZERO: begin
                        if (bits[7] != (state == ALIGN_ONE))
                            reject(1);
                        else
                            state <= remaining == 1 ? START : ALIGN_ZERO;
                    end
                    default: ;
                endcase
            end

            if (state == START) begin
                step <= SPLIT;
                state <= ISSUE;
            end
            if (implicit_root_split) begin
                if (ALLOW_MIXED)
                    open_root(1'b1);
                else
                    reject(0);
            end else if (state == ISSUE && command_ready && !seed_busy)
                state <= RESPONSE;

            if (state == RESPONSE && bin_valid) begin
                if (!PRELOAD_SYNTAX_CONTEXTS && command_mode == 0) initialized[context_id] <= 1;
                state <= ISSUE;
                case (step)
                    SPLIT: begin
                        if (bin_data && !ALLOW_MIXED)
                            reject(0);
                        else
                            open_root(bin_data);
                    end
                    PART: if (!bin_data) reject(0); else step <= PREV;
                    PREV: begin
                        if (bin_data)
                            step <= MPM_FIRST;
                        else if (ALLOW_ANGULAR) begin
                            mode_remaining <= 5;
                            mode_suffix <= 0;
                            step <= REM_LUMA;
                        end else
                            reject(0);
                    end
                    MPM_FIRST: begin
                        cu_luma_mode <= bin_data ? candidate1 : candidate0;
                        step <= bin_data ? MPM_SECOND : CHROMA;
                    end
                    MPM_SECOND: begin
                        if (bin_data && !ALLOW_ANGULAR)
                            reject(0);
                        else begin
                            if (bin_data) cu_luma_mode <= candidate2;
                            step <= CHROMA;
                        end
                    end
                    REM_LUMA: begin
                        mode_suffix <= mode_suffix_next;
                        mode_remaining <= mode_remaining - 1'b1;
                        if (mode_remaining == 1) begin
                            cu_luma_mode <= remap_luma(mode_suffix_next);
                            step <= CHROMA;
                        end
                    end
                    CHROMA: begin
                        cu_cb_dc <= 0;
                        cu_cr_dc <= 0;
                        if (!bin_data) begin
                            cu_chroma_mode <= cu_luma_mode;
                            step <= CB;
                        end else if (ALLOW_ANGULAR) begin
                            mode_remaining <= 2;
                            mode_suffix <= 0;
                            step <= CHROMA_EXPLICIT;
                        end else
                            reject(0);
                    end
                    CHROMA_EXPLICIT: begin
                        mode_suffix <= mode_suffix_next;
                        mode_remaining <= mode_remaining - 1'b1;
                        if (mode_remaining == 1) begin
                            cu_chroma_mode <= explicit_chroma(mode_suffix_next[1:0]);
                            step <= CB;
                        end
                    end
                    CB: if (bin_data && !ALLOW_CHROMA_DC && !FIRST_CTU_AC) reject(0); else begin
                        cb_coded <= bin_data;
                        step <= CR;
                    end
                    CR: if (bin_data && !ALLOW_CHROMA_DC && !FIRST_CTU_AC) reject(0); else begin
                        cr_coded <= bin_data;
                        component <= 0;
                        step <= Y;
                    end
                    Y: begin
                        if (FIRST_CTU_AC) begin
                            y_coded <= bin_data;
                            if (DESCRIBE_TUS) state <= AC_DESCRIPTOR;
                            else if (bin_data) state <= AC_START;
                            else finish_ac_tu();
                        end else if (bin_data)
                            step <= LAST_X;
                        else
                            accept_level(0, 0);
                    end
                    LAST_X: if (bin_data) reject(0); else step <= LAST_Y;
                    LAST_Y: if (bin_data) reject(0); else step <= GT1;
                    GT1: begin
                        abs_level <= 1;
                        step <= bin_data ? GT2 : SIGN;
                    end
                    GT2: begin
                        abs_level <= bin_data ? 16'd3 : 16'd2;
                        step <= SIGN;
                    end
                    SIGN: begin
                        if (abs_level == 3) begin
                            negative <= bin_data;
                            rice_prefix <= 0;
                            step <= PREFIX;
                        end else
                            accept_level(abs_level, bin_data);
                    end
                    PREFIX: begin
                        if (bin_data) begin
                            if (rice_prefix == 12) reject(0);
                            else rice_prefix <= rice_prefix + 1'b1;
                        end else if (rice_prefix <= 3)
                            accept_level(16'd3 + 16'(rice_prefix), negative);
                        else begin
                            rice_left <= rice_prefix - 4'd3;
                            abs_level <= (16'd1 << (rice_prefix - 4'd3)) + 16'd5;
                            coeff_suffix <= 0;
                            step <= SUFFIX;
                        end
                    end
                    SUFFIX: begin
                        coeff_suffix <= coeff_suffix_next;
                        rice_left <= rice_left - 1'b1;
                        if (rice_left == 1)
                            accept_level(abs_level + coeff_suffix_next, negative);
                    end
                    END_CTU: begin
                        if (FIRST_CTU_AC && AC_FIRST_ONLY && root_index == 16'(FIRST_ROOTS-1)) begin
                            result_supported <= 1;
                            state <= RESULT;
                        end else if (bin_data != (root_index == 16'(ROOT_COLUMNS*ROOT_ROWS-1)))
                            reject(0);
                        else if (bin_data) begin
                            result_supported <= 1;
                            state <= RESULT;
                        end else begin
                            root_index <= root_index + 1'b1;
                            if (ctu_column == 16'(ROOT_COLUMNS-1)) begin
                                ctu_column <= 0;
                                ctu_row <= ctu_row + 1'b1;
                            end else
                                ctu_column <= ctu_column + 1'b1;
                            step <= SPLIT;
                        end
                    end
                    default: reject(1);
                endcase
            end
            if (cu_valid && cu_ready) begin
                if (!cu_split || !leaf_index[1]) begin
                    left_top <= cu_luma_mode;
                    if (leaf_index[0])
                        upper_right <= cu_luma_mode;
                    else
                        upper_left <= cu_luma_mode;
                end
                if (!cu_split || leaf_index[1])
                    left_bottom <= cu_luma_mode;
                if (last_leaf)
                    step <= END_CTU;
                else begin
                    leaf_index <= leaf_index + 1'b1;
                    step <= PART;
                end
                state <= ISSUE;
            end
            if (state == AC_START && ac_start_ready)
                state <= AC_ACTIVE;
            if (tu_valid && tu_ready) begin
                if (tu_coded)
                    state <= AC_START;
                else
                    finish_ac_tu();
            end
            if (ac_active && ac_finished)
                finish_ac_tu();
            if (ac_active && ac_error)
                reject(0);
            if (result_valid && result_ready) begin
                remaining <= 0;
                state <= last_byte ? IDLE : DRAIN;
            end
            if ((cabac_error && consume_cabac) ||
                (remaining == 0 && last_byte && (consume_header || (consume_cabac && bit_ready))))
                reject(1);
        end
    end
endmodule
