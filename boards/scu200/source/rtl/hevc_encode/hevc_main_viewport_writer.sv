`timescale 1ns/1ps

// Fixed 128x64 Main IDR. One slice, 32 unsplit planar CTUs, and one
// signed DC coefficient per coded transform block in Y/Cb/Cr order.
module hevc_main_viewport_writer (
    input logic clk, reset, start,
    input logic levels_valid,
    output logic levels_ready,
    input logic signed [9:0] level_y, level_cb, level_cr,
    output logic byte_valid,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last, error
);
    localparam logic [5:0] NEXT_LPS [0:63] = '{
        6'd0,
        6'd0,
        6'd1,
        6'd2,
        6'd2,
        6'd4,
        6'd4,
        6'd5,
        6'd6,
        6'd7,
        6'd8,
        6'd9,
        6'd9,
        6'd11,
        6'd11,
        6'd12,
        6'd13,
        6'd13,
        6'd15,
        6'd15,
        6'd16,
        6'd16,
        6'd18,
        6'd18,
        6'd19,
        6'd19,
        6'd21,
        6'd21,
        6'd22,
        6'd22,
        6'd23,
        6'd24,
        6'd24,
        6'd25,
        6'd26,
        6'd26,
        6'd27,
        6'd27,
        6'd28,
        6'd29,
        6'd29,
        6'd30,
        6'd30,
        6'd30,
        6'd31,
        6'd32,
        6'd32,
        6'd33,
        6'd33,
        6'd33,
        6'd34,
        6'd34,
        6'd35,
        6'd35,
        6'd35,
        6'd36,
        6'd36,
        6'd36,
        6'd37,
        6'd37,
        6'd37,
        6'd38,
        6'd38,
        6'd63
    };
    localparam int HEADER_BYTES = 89;
    // Context indices for split, luma MPM, chroma mode, chroma CBF, luma
    // CBF, then last x/y and greater-1/2 for each of luma and chroma.
    localparam logic [6:0] INITIAL [0:12] = '{
        7'd0, 7'd1, 7'd16, 7'd0, 7'd31, 7'd15, 7'd15,
        7'd32, 7'd16, 7'd16, 7'd16, 7'd78, 7'd30
    };
    typedef enum logic [1:0] {IDLE, HEADER, SLICE, FINISH} state_t;
    typedef enum logic [4:0] {
        LOAD, SPLIT, PREV, MPM, CHROMA, CB, CR, LUMA, PREPARE,
        LAST_X, LAST_Y, GREATER_1, GREATER_2, SIGN, RICE_PREFIX,
        RICE_SUFFIX, CTU_END
    } step_t;

    state_t state;
    step_t step;
    logic [6:0] context_state [0:12], header_index;
    localparam logic [7:0] header [0:HEADER_BYTES-1] = '{
        8'h00, 8'h00, 8'h00, 8'h01, 8'h40, 8'h01, 8'h0c, 8'h01, 8'hff, 8'hff, 8'h01, 8'h60,
        8'h00, 8'h00, 8'h03, 8'h00, 8'h90, 8'h00, 8'h00, 8'h03, 8'h00, 8'h00, 8'h03, 8'h00,
        8'h1e, 8'h95, 8'h94, 8'h09, 8'h00, 8'h00, 8'h00, 8'h01, 8'h42, 8'h01, 8'h01, 8'h01,
        8'h60, 8'h00, 8'h00, 8'h03, 8'h00, 8'h90, 8'h00, 8'h00, 8'h03, 8'h00, 8'h00, 8'h03,
        8'h00, 8'h1e, 8'ha0, 8'h10, 8'h20, 8'h41, 8'h65, 8'h95, 8'h96, 8'haf, 8'h0b, 8'h9a,
        8'h02, 8'h00, 8'h00, 8'h03, 8'h00, 8'h02, 8'h00, 8'h00, 8'h03, 8'h00, 8'h3c, 8'h10,
        8'h00, 8'h00, 8'h00, 8'h01, 8'h44, 8'h01, 8'hc0, 8'h71, 8'h81, 8'ha4, 8'h80, 8'h00,
        8'h00, 8'h01, 8'h28, 8'h01, 8'haf
    };
    logic [3:0] context_index, residual_context;
    logic [4:0] ctus_done;
    logic [1:0] component;
    logic signed [9:0] coefficients [0:2];
    logic [9:0] magnitude, remainder, rice_suffix;
    logic [3:0] suffix_width, prefix_left, suffix_left;
    logic core_valid, core_ready, core_last;
    logic [7:0] core_data;
    logic bin_valid, bin_ready, bin_data, bin_mps;
    logic [5:0] bin_probability;
    logic [1:0] bin_mode;
    logic queued_bin_valid, core_bin_ready;
    logic [1:0] queued_bin_mode;
    logic [5:0] queued_bin_probability;
    logic queued_bin_mps, queued_bin_data;
    logic [1:0] zeros;
    logic insert_escape, payload_pending, payload_last, payload_pop;
    logic [7:0] payload_data;


    function automatic logic [3:0] rice_order(input logic [9:0] remaining);
        logic [3:0] order;
        order = 0;
        for (int bit_index = 1; bit_index < 9; bit_index++)
            if (remaining >= 10'(2 + (1 << bit_index)))
                order = 4'(bit_index);
        return order;
    endfunction

    assign magnitude = coefficients[component] < 0 ?
                       10'(-coefficients[component]) : 10'(coefficients[component]);
    assign remainder = magnitude - 10'd3;
    assign suffix_width = rice_order(remainder);
    assign residual_context = component == 0 ? 4'd5 : 4'd9;

    assign levels_ready = !reset && !start && state == SLICE && step == LOAD;
    assign bin_valid = state == SLICE && step != LOAD && step != PREPARE;
    assign bin_ready = !reset && !start && (!queued_bin_valid || core_bin_ready);
    assign {bin_probability, bin_mps} = context_state[context_index];
    assign insert_escape = zeros == 2 && payload_data <= 3;
    assign payload_pop = !reset && !start && state != HEADER &&
                         payload_pending && byte_ready && !insert_escape;
    assign core_ready = !reset && !start && (state == SLICE || state == FINISH) &&
                        (!payload_pending || payload_pop);

    always_comb begin
        byte_valid = 0;
        byte_data = 0;
        byte_last = 0;
        if (!reset && !start) begin
            case (state)
                HEADER: begin
                    byte_valid = 1;
                    byte_data = header[header_index];
                end
                SLICE, FINISH: begin
                    byte_valid = payload_pending;
                    byte_data = insert_escape ? 8'd3 : payload_data;
                    byte_last = payload_pending && payload_last && !insert_escape;
                end
                default: ;
            endcase
        end
    end

    hevc_cabac_writer cabac (
        .clk, .reset, .start,
        .bin_valid(queued_bin_valid), .bin_ready(core_bin_ready), .bin_mode(queued_bin_mode),
        .bin_probability(queued_bin_probability), .bin_mps(queued_bin_mps), .bin_data(queued_bin_data),
        .byte_valid(core_valid), .byte_ready(core_ready), .byte_data(core_data),
        .byte_last(core_last), .error
    );

    // Commit context transitions at enqueue. The registered bin carries the
    // previous context state to the arithmetic coder and cannot be overtaken.
    always_ff @(posedge clk) begin
        if (reset || start) queued_bin_valid <= 0;
        else if (bin_ready) begin
            queued_bin_valid <= bin_valid;
            if (bin_valid)
                {queued_bin_mode, queued_bin_probability, queued_bin_mps, queued_bin_data}
                    <= {bin_mode, bin_probability, bin_mps, bin_data};
        end
    end

    always_comb begin
        context_index = 0;
        bin_mode = 0;
        bin_data = 0;
        case (step)
            SPLIT: ;
            PREV: begin context_index = 1; bin_data = 1; end
            MPM: bin_mode = 1;
            CHROMA: context_index = 2;
            CB: begin context_index = 3; bin_data = coefficients[1] != 0; end
            CR: begin context_index = 3; bin_data = coefficients[2] != 0; end
            LUMA: begin context_index = 4; bin_data = coefficients[0] != 0; end
            LAST_X: context_index = residual_context;
            LAST_Y: context_index = residual_context + 4'd1;
            GREATER_1: begin context_index = residual_context + 4'd2; bin_data = magnitude > 1; end
            GREATER_2: begin context_index = residual_context + 4'd3; bin_data = magnitude > 2; end
            SIGN: begin bin_mode = 1; bin_data = coefficients[component] < 0; end
            RICE_PREFIX: begin bin_mode = 1; bin_data = prefix_left != 0; end
            RICE_SUFFIX: begin bin_mode = 1; bin_data = 1'(rice_suffix >> (suffix_left - 4'd1)); end
            CTU_END: begin bin_mode = 2; bin_data = ctus_done == 31; end
            default: ;
        endcase
    end

    task automatic next_component;
        if (component == 2)
            step <= CTU_END;
        else begin
            component <= component + 1'b1;
            step <= PREPARE;
        end
    endtask

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            payload_pending <= 0;
        end else if (start) begin
            state <= HEADER;
            step <= LOAD;
            header_index <= 0;
            ctus_done <= 0;
            zeros <= 0;
            payload_pending <= 0;
            for (int i = 0; i < 13; i++)
                context_state[i] <= INITIAL[i];
        end else begin
            if (state == HEADER && byte_ready) begin
                if (header_index == 7'(HEADER_BYTES-1)) state <= SLICE;
                else header_index <= header_index + 1'b1;
            end
            if (levels_valid && levels_ready) begin
                coefficients[0] <= level_y;
                coefficients[1] <= level_cb;
                coefficients[2] <= level_cr;
                step <= SPLIT;
            end
            if (state == SLICE && step == PREPARE) begin
                if (magnitude == 0) next_component();
                else step <= LAST_X;
            end
            if (bin_valid && bin_ready) begin
                if (bin_mode == 0) begin
                    if (bin_data != bin_mps)
                        context_state[context_index] <= {NEXT_LPS[bin_probability],
                                                          bin_mps ^ (bin_probability == 0)};
                    else if (bin_probability < 62)
                        context_state[context_index] <= {bin_probability + 6'd1, bin_mps};
                end
                case (step)
                    SPLIT: step <= PREV;
                    PREV: step <= MPM;
                    MPM: step <= CHROMA;
                    CHROMA: step <= CB;
                    CB: step <= CR;
                    CR: step <= LUMA;
                    LUMA: begin component <= 0; step <= PREPARE; end
                    LAST_X: step <= LAST_Y;
                    LAST_Y: step <= GREATER_1;
                    GREATER_1: step <= magnitude > 1 ? GREATER_2 : SIGN;
                    GREATER_2: step <= SIGN;
                    SIGN: if (magnitude >= 3) begin
                        prefix_left <= remainder < 3 ? remainder[3:0] : 4'd3 + suffix_width;
                        suffix_left <= remainder < 3 ? 4'd0 : suffix_width;
                        rice_suffix <= remainder - 10'd2 - (10'd1 << suffix_width);
                        step <= RICE_PREFIX;
                    end else next_component();
                    RICE_PREFIX: if (prefix_left != 0) prefix_left <= prefix_left - 1'b1;
                                 else if (suffix_left != 0) step <= RICE_SUFFIX;
                                 else next_component();
                    RICE_SUFFIX: if (suffix_left == 1) next_component();
                                 else suffix_left <= suffix_left - 1'b1;
                    CTU_END: if (ctus_done == 31) state <= FINISH;
                             else begin
                                 ctus_done <= ctus_done + 1'b1;
                                 step <= LOAD;
                             end
                    default: ;
                endcase
            end
            if (payload_pop) payload_pending <= 0;
            if (core_valid && core_ready) begin
                payload_pending <= 1;
                payload_data <= core_data;
                payload_last <= core_last;
            end
            if ((state == SLICE || state == FINISH) && byte_valid && byte_ready) begin
                zeros <= byte_data == 0 ? zeros + 1'b1 : 2'd0;
                if (byte_last) state <= IDLE;
            end
        end
    end
endmodule
