`timescale 1ns/1ps
// Main-profile diagonal residual_coding, no sign hiding or transform skip.
// Contexts persist between TUs in the slice. Output is sparse reverse scan.
module hevc_residual_diag #(
    parameter bit PRELOAD_CONTEXTS = 0,
    parameter bit PREPARE_GROUP_CONTEXTS = 0
) (
    input logic clk, reset, slice_start,
    input logic start_valid,
    output logic start_ready,
    input logic [5:0] slice_qp,
    input logic [1:0] start_component,
    input logic [2:0] start_log2_size,
    output logic cmd_valid, cmd_bypass,
    input logic cmd_ready,
    output logic [5:0] cmd_probability,
    output logic cmd_mps,
    input logic bin_valid, bin_data,
    output logic bin_ready,
    input logic [5:0] bin_probability,
    input logic bin_mps,
    output logic coeff_valid,
    input logic coeff_ready,
    output logic [1:0] component,
    output logic [2:0] log2_size,
    output logic [4:0] coeff_x, coeff_y,
    output logic signed [15:0] coeff_level,
    output logic done, error
);
    typedef enum logic [4:0] {
        IDLE, LAST_X, LAST_Y, LAST_X_SUFFIX, LAST_Y_SUFFIX, LAST_FINISH, SUFFIX_Y_PREP,
        GROUP_PREP, GROUP_FLAG, SIGNIFICANCE, LEVEL_PREP, GREATER1, GREATER2_PREP,
        GREATER2, SIGN_PREP, SIGNS, LEVEL_SELECT, RICE_PREFIX, RICE_SUFFIX,
        EMIT, GROUP_NEXT, DONE, ERROR
    } step_t;
    // CABAC last coordinate x/y, group/significance, greater-than 1 and 2.
    localparam int LAST_X_BASE=0, LAST_Y_BASE=18, GROUP_BASE=36, SIGNIFICANCE_BASE=40,
                   GREATER1_BASE=84, GREATER2_BASE=108;
    localparam logic [7:0] INIT[0:113] = '{
        110,110,124,125,140,153,125,127,140,109,111,143,127,111,79,108,123,63,
        110,110,124,125,140,153,125,127,140,109,111,143,127,111,79,108,123,63,
        91,171,134,141,
        111,111,125,110,110,94,124,108,124,107,125,141,179,153,125,107,125,141,179,153,
        125,107,125,141,179,153,125,140,139,182,182,152,136,152,136,153,136,139,111,136,139,111,141,111,
        140,92,137,138,140,152,138,139,153,74,149,92,139,107,122,152,140,179,166,182,140,227,122,197,
        138,153,136,167,152,152
    };
    typedef logic [63:0][5:0] scan_table_t;

    function automatic scan_table_t make_scan(input int side);
        scan_table_t result;
        int rank;
        result = '0;
        rank = 0;
        for (int diagonal=0; diagonal<2*side-1; diagonal++)
            for (int x=0; x<side; x++)
                if (diagonal >= x && diagonal-x < side) begin
                    result[rank] = {3'(diagonal-x),3'(x)};
                    rank++;
                end
        return result;
    endfunction

    function automatic scan_table_t inverse_scan(input int side);
        scan_table_t forward_table, result;
        result = '0;
        forward_table = make_scan(side);
        for (int rank=0; rank<side*side; rank++)
            result[forward_table[rank]] = 6'(rank);
        return result;
    endfunction

    localparam scan_table_t SCAN2=make_scan(2), SCAN4=make_scan(4), SCAN8=make_scan(8),
                           INVERSE2=inverse_scan(2), INVERSE4=inverse_scan(4), INVERSE8=inverse_scan(8);

    step_t state;
    logic pending, active_bin;
    logic [6:0] ctx;
    logic [113:0] initialized;
    logic [6:0] probability_table [0:113];
    logic [5:0] initial_probability;
    logic initial_mps;
    logic seed_busy, seed_write;
    logic [6:0] seed_write_index, seed_write_value;
    wire update_context = bin_valid && bin_ready && !cmd_bypass;

    logic [3:0] last_x_prefix, last_y_prefix, current_prefix, prefix_max;
    logic [2:0] last_shift;
    logic [4:0] last_offset;
    logic [4:0] last_x, last_y, last_base, last_suffix;
    logic [4:0] suffix_remaining;
    logic [4:0] last_suffix_next;
    logic [5:0] last_group_xy, last_group, group_index, group_xy, local_xy, coeff_xy;
    logic [3:0] last_local, scan_position;
    logic [63:0] group_flags;
    logic group_right, group_below, implied_dc;
    logic [1:0] group_neighbors, group_neighbors_next;
    logic [2:0] max_group_coord;
    logic [5:0] sig_offset;
    logic [6:0] group_flag_ctx, sig_ctx_base, sig_ctx_dc;
    logic [3:0] positions [0:15];
    logic [15:0] signs;
    logic [7:0] greater1;
    logic [4:0] sig_count, level_index, greater_limit;
    logic [1:0] ctx_set, greater_context;
    logic found_greater1, greater2;
    logic [2:0] first_greater1;
    logic [2:0] rice, base_level;
    logic [4:0] unary_count;
    logic [31:0] remaining_base, suffix, suffix_next, magnitude;

    assign start_ready = !reset && state == IDLE && !seed_busy;
    assign done = !reset && state == DONE;
    assign error = !reset && state == ERROR;
    assign coeff_valid = !reset && state == EMIT;
    assign coeff_x = {group_xy[2:0],coeff_xy[1:0]};
    assign coeff_y = {group_xy[5:3],coeff_xy[4:3]};
    assign coeff_level = signs[level_index[3:0]] ? -$signed(magnitude[15:0]) : $signed(magnitude[15:0]);
    assign current_prefix = state == LAST_X ? last_x_prefix : last_y_prefix;
    assign prefix_max = (4'(log2_size) << 1) - 4'd1;
    if (PREPARE_GROUP_CONTEXTS) begin : coordinate_registers
        always_ff @(posedge clk) begin
            if (start_valid && start_ready) begin
                last_offset <= start_component != 0 ? 5'd15 :
                               start_log2_size == 3 ? 5'd3 : start_log2_size == 4 ? 5'd6 : 5'd10;
                last_shift <= start_component == 0 ? 3'd1 : start_log2_size - 3'd2;
            end
        end
    end else if (PRELOAD_CONTEXTS) begin : coordinate_tables
        // Only sizes 8, 16 and 32 reach a last-coordinate command.
        assign last_offset = component != 0 ? 5'd15 :
                             log2_size == 3 ? 5'd3 : log2_size == 4 ? 5'd6 : 5'd10;
        assign last_shift = component == 0 ? 3'd1 : log2_size - 3'd2;
    end else begin : coordinate_formulas
        assign last_offset = component == 0 ? 5'(3*(32'(log2_size)-2)+((32'(log2_size)-1)>>2)) : 5'd15;
        assign last_shift = component == 0 ? (log2_size + 3'd1) >> 2 : log2_size - 3'd2;
    end
    assign last_suffix_next = {last_suffix[3:0],bin_data};
    assign last_group_xy = {last_y[4:2],last_x[4:2]};
    assign last_group = log2_size == 3 ? INVERSE2[last_group_xy] :
                        log2_size == 4 ? INVERSE4[last_group_xy] : INVERSE8[last_group_xy];
    assign last_local = 4'(INVERSE4[{1'b0,last_y[1:0],1'b0,last_x[1:0]}]);
    assign group_xy = log2_size == 3 ? SCAN2[group_index] :
                      log2_size == 4 ? SCAN4[group_index] : SCAN8[group_index];
    assign max_group_coord = log2_size == 3 ? 3'd1 : log2_size == 4 ? 3'd3 : 3'd7;
    assign group_right = group_xy[2:0] < max_group_coord && group_flags[{group_xy[5:3],group_xy[2:0] + 3'd1}];
    assign group_below = group_xy[5:3] < max_group_coord && group_flags[{group_xy[5:3] + 3'd1,group_xy[2:0]}];
    assign group_neighbors_next = {group_below,group_right};
    assign local_xy = SCAN4[scan_position];
    assign coeff_xy = SCAN4[positions[level_index[3:0]]];
    assign sig_offset = component != 0 ? (log2_size == 3 ? 6'd36 : 6'd39) :
                        (log2_size == 3 ? 6'd9 : 6'd21) + (group_index == 0 ? 6'd0 : 6'd3);
    wire [6:0] group_flag_next = 7'(GROUP_BASE) + (component == 0 ? 7'd0 : 7'd2) +
                                 7'(|group_neighbors_next);
    wire [6:0] sig_base_next = 7'(SIGNIFICANCE_BASE) + 7'(sig_offset);
    wire [6:0] sig_dc_next = 7'(SIGNIFICANCE_BASE) +
                             (group_index == 0 ? (component == 0 ? 7'd0 : 7'd27) : 7'(sig_offset)+7'd2);

    if (PREPARE_GROUP_CONTEXTS) begin : cache_group
        // Right/below flags are final on the existing group setup clock.
        always_ff @(posedge clk) begin
            if (!reset && !slice_start && state == GROUP_PREP) begin
                group_neighbors <= group_neighbors_next;
                group_flag_ctx <= group_flag_next;
                sig_ctx_base <= sig_base_next;
                sig_ctx_dc <= sig_dc_next;
            end
        end
    end else begin : compute_group
        assign group_neighbors = group_neighbors_next;
        assign group_flag_ctx = group_flag_next;
        assign sig_ctx_base = sig_base_next;
        assign sig_ctx_dc = sig_dc_next;
    end
    assign greater_limit = sig_count < 8 ? sig_count : 5'd8;
    assign base_level = level_index >= 8 ? 3'd1 :
                        3'd1 + 3'(greater1[level_index[2:0]]) +
                        3'(found_greater1 && level_index == 5'(first_greater1) && greater2);
    assign suffix_next = {suffix[30:0],bin_data};

    function automatic logic [1:0] sig_increment(input logic [1:0] neighbors, x, y);
        case (neighbors)
            0: return 2'(({1'b0,x} + {1'b0,y}) <= 2);
            1: return y == 0 ? 2'd2 : y == 1 ? 2'd1 : 2'd0;
            2: return x == 0 ? 2'd2 : x == 1 ? 2'd1 : 2'd0;
            default: return 2'd2;
        endcase
    endfunction

    always_comb begin
        ctx = 0;
        active_bin = 1;
        cmd_bypass = 0;
        case (state)
            LAST_X, LAST_Y: ctx = 7'(state == LAST_X ? LAST_X_BASE : LAST_Y_BASE) +
                                  7'(last_offset) + 7'(current_prefix >> last_shift);
            LAST_X_SUFFIX, LAST_Y_SUFFIX, SIGNS, RICE_PREFIX: cmd_bypass = 1;
            RICE_SUFFIX: begin
                active_bin = suffix_remaining != 0;
                cmd_bypass = 1;
            end
            GROUP_FLAG: ctx = group_flag_ctx;
            SIGNIFICANCE: begin
                active_bin = !(scan_position == 0 && implied_dc && sig_count == 0);
                if (scan_position != 0)
                    ctx = sig_ctx_base + 7'(sig_increment(group_neighbors,local_xy[1:0],local_xy[4:3]));
                else
                    ctx = sig_ctx_dc;
            end
            GREATER1: ctx = 7'(GREATER1_BASE) + (component == 0 ? 7'd0 : 7'd16) +
                            {3'b000,ctx_set,2'b00} + 7'(greater_context);
            GREATER2: ctx = 7'(GREATER2_BASE) + (component == 0 ? 7'd0 : 7'd4) + 7'(ctx_set);
            default: active_bin = 0;
        endcase
    end
    assign cmd_valid = !reset && active_bin && !pending;
    assign bin_ready = !reset && pending;
    assign {cmd_probability,cmd_mps} = PRELOAD_CONTEXTS || initialized[ctx] ? probability_table[ctx] :
                                       {initial_probability,initial_mps};
    if (PRELOAD_CONTEXTS) begin : preload
        logic [6:0] seed_index;
        assign {initial_probability,initial_mps} = '0;
        hevc_context_preload #(.CONTEXTS(114)) seed (
            .clk, .reset, .slice_start, .slice_qp, .init_index(seed_index), .init_value(INIT[seed_index]),
            .busy(seed_busy), .write_valid(seed_write),
            .write_index(seed_write_index), .write_value(seed_write_value)
        );
    end else begin : lazy_init
        assign {seed_busy,seed_write,seed_write_index,seed_write_value} = '0;
        hevc_context_init context_init (
            .init_value(INIT[ctx]), .slice_qp_y(slice_qp),
            .probability(initial_probability), .mps(initial_mps)
        );
    end

    always_ff @(posedge clk) begin
        if (!reset && !slice_start && (seed_write || update_context))
            probability_table[seed_write ? seed_write_index : ctx] <=
                seed_write ? seed_write_value : {bin_probability,bin_mps};
    end

    task automatic save_position;
        positions[sig_count[3:0]] <= scan_position;
        sig_count <= sig_count + 1'b1;
    endtask

    task automatic coordinate_done;
        if (state == LAST_X)
            state <= LAST_Y;
        else if (last_x_prefix >= 4) begin
            last_suffix <= 0;
            suffix_remaining <= {1'b0,last_x_prefix} / 2 - 5'd1;
            state <= LAST_X_SUFFIX;
        end else
            state <= SUFFIX_Y_PREP;
    endtask

    always_ff @(posedge clk) begin
        if (reset || slice_start) begin
            if (!PRELOAD_CONTEXTS) initialized <= '0;
            pending <= 0;
            state <= IDLE;
        end else begin
            if (cmd_valid && cmd_ready)
                pending <= 1;
            if (bin_valid && bin_ready) begin
                pending <= 0;
                if (!PRELOAD_CONTEXTS && !cmd_bypass) initialized[ctx] <= 1;
                case (state)
                    LAST_X, LAST_Y: begin
                        if (state == LAST_X) begin
                            if (bin_data) last_x_prefix <= last_x_prefix + 1'b1;
                            if (!bin_data || current_prefix + 1'b1 == prefix_max)
                                last_x <= 5'(last_x_prefix) + 5'(bin_data);
                        end else begin
                            if (bin_data) last_y_prefix <= last_y_prefix + 1'b1;
                            if (!bin_data || current_prefix + 1'b1 == prefix_max)
                                last_y <= 5'(last_y_prefix) + 5'(bin_data);
                        end
                        if (!bin_data || current_prefix + 1'b1 == prefix_max)
                            coordinate_done();
                    end
                    LAST_X_SUFFIX, LAST_Y_SUFFIX: begin
                        last_suffix <= last_suffix_next;
                        suffix_remaining <= suffix_remaining - 1'b1;
                        if (suffix_remaining == 1) begin
                            if (state == LAST_X_SUFFIX) begin
                                last_x <= last_base + last_suffix_next;
                                state <= SUFFIX_Y_PREP;
                            end else begin
                                last_y <= last_base + last_suffix_next;
                                state <= LAST_FINISH;
                            end
                        end
                    end
                    GROUP_FLAG: begin
                        group_flags[group_xy] <= bin_data;
                        state <= bin_data ? SIGNIFICANCE : GROUP_NEXT;
                    end
                    SIGNIFICANCE: begin
                        if (bin_data)
                            save_position();
                        scan_position <= scan_position - 1'b1;
                        if (scan_position == 0)
                            state <= LEVEL_PREP;
                    end
                    GREATER1: begin
                        greater1[level_index[2:0]] <= bin_data;
                        if (bin_data) begin
                            greater_context <= 0;
                            if (!found_greater1) begin
                                found_greater1 <= 1;
                                first_greater1 <= level_index[2:0];
                            end
                        end else if (greater_context != 0 && greater_context != 3)
                            greater_context <= greater_context + 1'b1;
                        level_index <= level_index + 1'b1;
                        if (level_index + 1'b1 == greater_limit)
                            state <= GREATER2_PREP;
                    end
                    GREATER2: begin
                        greater2 <= bin_data;
                        state <= SIGN_PREP;
                    end
                    SIGNS: begin
                        signs[level_index[3:0]] <= bin_data;
                        if (level_index + 1'b1 == sig_count) begin
                            level_index <= 0;
                            state <= LEVEL_SELECT;
                        end else
                            level_index <= level_index + 1'b1;
                    end
                    RICE_PREFIX: begin
                        if (bin_data) begin
                            if (unary_count == 17)
                                state <= ERROR;
                            else
                                unary_count <= unary_count + 1'b1;
                        end else begin
                            if (unary_count < 3)
                                remaining_base <= 32'(unary_count) << rice;
                            else
                                remaining_base <= ((32'd1 << (unary_count-5'd3)) + 32'd2) << rice;
                            suffix_remaining <= (unary_count < 3 ? 5'd0 : unary_count - 5'd3) + 5'(rice);
                            suffix <= 0;
                            state <= RICE_SUFFIX;
                        end
                    end
                    RICE_SUFFIX: begin
                        suffix <= suffix_next;
                        suffix_remaining <= suffix_remaining - 1'b1;
                        if (suffix_remaining == 1) begin
                            magnitude <= remaining_base + suffix_next + 32'(base_level);
                            state <= remaining_base + suffix_next + 32'(base_level) > 32767 ? ERROR : EMIT;
                        end
                    end
                    default: state <= ERROR;
                endcase
            end
            case (state)
                IDLE: if (start_valid && start_ready) begin
                    component <= start_component;
                    log2_size <= start_log2_size;
                    last_x_prefix <= 0;
                    last_y_prefix <= 0;
                    greater_context <= 1;
                    group_flags <= 0;
                    state <= start_log2_size >= 3 && start_log2_size <= 5 && start_component <= 2 ?
                             LAST_X : ERROR;
                end
                SUFFIX_Y_PREP: begin
                    if (last_y_prefix >= 4) begin
                        last_suffix <= 0;
                        suffix_remaining <= {1'b0,last_y_prefix} / 2 - 5'd1;
                        state <= LAST_Y_SUFFIX;
                    end else
                        state <= LAST_FINISH;
                end
                LAST_FINISH: begin
                    group_index <= last_group;
                    state <= GROUP_PREP;
                end
                GROUP_PREP: begin
                    implied_dc <= group_index != 0 && group_index != last_group;
                    sig_count <= 0;
                    scan_position <= 15;
                    state <= SIGNIFICANCE;
                    if (group_index == last_group) begin
                        group_flags[group_xy] <= 1;
                        positions[0] <= last_local;
                        sig_count <= 1;
                        scan_position <= last_local - 1'b1;
                        if (last_local == 0)
                            state <= LEVEL_PREP;
                    end else if (group_index == 0)
                        group_flags[group_xy] <= 1;
                    else
                        state <= GROUP_FLAG;
                end
                SIGNIFICANCE: if (!active_bin) begin
                    save_position();
                    state <= LEVEL_PREP;
                end
                LEVEL_PREP: begin
                    ctx_set <= (group_index != 0 && component == 0 ? 2'd2 : 2'd0) +
                               2'(group_index != last_group && greater_context == 0);
                    if (sig_count == 0)
                        state <= GROUP_NEXT;
                    else begin
                        greater_context <= 1;
                        found_greater1 <= 0;
                        greater1 <= 0;
                        greater2 <= 0;
                        level_index <= 0;
                        rice <= 0;
                        state <= GREATER1;
                    end
                end
                GREATER2_PREP: state <= found_greater1 ? GREATER2 : SIGN_PREP;
                SIGN_PREP: begin
                    level_index <= 0;
                    state <= SIGNS;
                end
                LEVEL_SELECT: begin
                    unary_count <= 0;
                    if (level_index >= 8 || base_level ==
                        (found_greater1 && level_index == 5'(first_greater1) ? 3'd3 : 3'd2))
                        state <= RICE_PREFIX;
                    else begin
                        magnitude <= 32'(base_level);
                        state <= EMIT;
                    end
                end
                RICE_SUFFIX: if (suffix_remaining == 0) begin
                    magnitude <= remaining_base + 32'(base_level);
                    state <= remaining_base + 32'(base_level) > 32767 ? ERROR : EMIT;
                end
                EMIT: if (coeff_ready) begin
                    if (magnitude > (32'd3 << rice) && rice < 4)
                        rice <= rice + 1'b1;
                    if (level_index + 1'b1 == sig_count)
                        state <= GROUP_NEXT;
                    else begin
                        level_index <= level_index + 1'b1;
                        state <= LEVEL_SELECT;
                    end
                end
                GROUP_NEXT: begin
                    group_index <= group_index - 1'b1;
                    state <= group_index == 0 ? DONE : GROUP_PREP;
                end
                DONE, ERROR: state <= IDLE;
                default: ;
            endcase
        end
    end

    always_comb begin
        logic [3:0] prefix;
        prefix = state == LAST_X_SUFFIX ? last_x_prefix : last_y_prefix;
        last_base = ((5'd2 + 5'(prefix[0])) << ((prefix >> 1) - 4'd1));
    end
endmodule
