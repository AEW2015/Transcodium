// Four sub_mb_type syntax elements following a coded P_8x8 or B_8x8.
// Packed outputs are low-index first: types/widths/heights in 4-bit lanes
// and prediction modes/subpartition counts in 3-bit lanes.
module avc_cabac_sub_mb_type (
    input  logic        clk, rst,
    input  logic        mb_valid,
    output logic        mb_ready,
    input  logic [15:0] mb_address,
    input  logic [3:0]  mb_slice_type,
    input  logic [5:0]  mb_type,

    output logic        lookup_valid,
    input  logic        lookup_ready,
    output logic [8:0]  lookup_index,
    input  logic        context_valid,
    output logic        context_ready,
    input  logic [5:0]  context_state,
    input  logic        context_mps,
    output logic        update_valid,
    input  logic        update_ready,
    output logic [8:0]  update_index,
    output logic [5:0]  update_state,
    output logic        update_mps,

    output logic        cmd_valid,
    input  logic        cmd_ready,
    output logic [1:0]  cmd_mode,
    output logic [5:0]  cmd_state,
    output logic        cmd_mps,
    input  logic        rsp_valid,
    output logic        rsp_ready,
    input  logic        rsp_bin, rsp_context_valid,
    input  logic [5:0]  rsp_state,
    input  logic        rsp_mps, rsp_error,

    output logic        result_valid,
    input  logic        result_ready,
    output logic [15:0] result_address,
    output logic        result_error,
    output logic [15:0] result_types, result_widths, result_heights,
    output logic [11:0] result_modes, result_counts
);
    localparam logic [2:0] L0 = 1, L1 = 2, BI = 3, DIRECT = 4;
    typedef enum logic [2:0] {IDLE, LOOKUP, CONTEXT, COMMAND, RESPONSE, UPDATE, RESULT} phase_t;
    typedef enum logic [3:0] {P_HEAD, P_SHAPE, P_SMALL, B_HEAD, B_SHORT, B_SINGLE, B_GROUP,
                             B_ESCAPE, B_HIGH, B_LOW, B_TOP} bin_t;
    phase_t phase;
    bin_t bin_select;
    logic active_b, is_p, is_b, saved_bin, b_large, high_bin;
    logic [1:0] index;

    assign is_p = (mb_slice_type == 0 || mb_slice_type == 5) && mb_type == 3;
    assign is_b = (mb_slice_type == 1 || mb_slice_type == 6) && mb_type == 22;
    assign mb_ready = !rst && phase == IDLE;
    assign lookup_valid = !rst && phase == LOOKUP;
    assign context_ready = !rst && phase == CONTEXT;
    assign update_valid = !rst && phase == UPDATE;
    assign update_index = lookup_index;
    assign cmd_valid = !rst && phase == COMMAND;
    assign cmd_mode = 2'd0;
    assign rsp_ready = !rst && phase == RESPONSE;
    assign result_valid = !rst && phase == RESULT;

    for (genvar part = 0; part < 4; part++) begin : metadata
        logic [3:0] sub_type;
        logic [2:0] mode, count;
        logic [3:0] width, height;
        assign sub_type = result_types[part*4 +: 4];
        assign result_modes[part*3 +: 3] = result_error ? 3'd0 : mode;
        assign result_counts[part*3 +: 3] = result_error ? 3'd0 : count;
        assign result_widths[part*4 +: 4] = result_error ? 4'd0 : width;
        assign result_heights[part*4 +: 4] = result_error ? 4'd0 : height;
        always_comb begin
            mode = L0;
            count = 1;
            width = 8;
            height = 8;
            if (!active_b) begin
                case (sub_type)
                    1: begin count = 2; height = 4; end
                    2: begin count = 2; width = 4; end
                    3: begin count = 4; width = 4; height = 4; end
                    default: ;
                endcase
            end else begin
                case (sub_type)
                    0: mode = DIRECT;
                    2, 6, 7, 11: mode = L1;
                    3, 8, 9, 12: mode = BI;
                    default: ;
                endcase
                if (sub_type == 0 || sub_type >= 10) begin
                    // Table 7-18 describes 4x4 partitions for the Direct type.
                    // Reference derivation separately applies direct_8x8_inference_flag.
                    count = 4;
                    width = 4;
                    height = 4;
                end else if (sub_type >= 4) begin
                    count = 2;
                    if (sub_type[0]) width = 4;
                    else height = 4;
                end
            end
        end
    end

    task automatic decision(input bin_t next_bin, input logic [8:0] context_index);
        bin_select <= next_bin;
        lookup_index <= context_index;
        phase <= LOOKUP;
    endtask

    task automatic finish_sub(input logic [3:0] sub_type);
        result_types[{index, 2'b00} +: 4] <= sub_type;
        if (index == 3) phase <= RESULT;
        else begin
            index <= index + 1'b1;
            if (active_b) decision(B_HEAD, 9'd36);
            else decision(P_HEAD, 9'd21);
        end
    endtask

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
            bin_select <= P_HEAD;
            active_b <= 0;
            saved_bin <= 0;
            b_large <= 0;
            high_bin <= 0;
            index <= 0;
            lookup_index <= 0;
            update_state <= 0;
            update_mps <= 0;
            cmd_state <= 0;
            cmd_mps <= 0;
            result_address <= 0;
            result_error <= 0;
            result_types <= 0;
        end else case (phase)
            IDLE: if (mb_valid) begin
                active_b <= is_b;
                result_address <= mb_address;
                result_error <= !(is_p || is_b);
                result_types <= 0;
                index <= 0;
                if (is_p) decision(P_HEAD, 9'd21);
                else if (is_b) decision(B_HEAD, 9'd36);
                else phase <= RESULT;
            end
            LOOKUP: if (lookup_ready) phase <= CONTEXT;
            CONTEXT: if (context_valid) begin
                cmd_state <= context_state;
                cmd_mps <= context_mps;
                phase <= COMMAND;
            end
            COMMAND: if (cmd_ready) phase <= RESPONSE;
            RESPONSE: if (rsp_valid) begin
                if (rsp_error || !rsp_context_valid) begin
                    result_error <= 1;
                    phase <= RESULT;
                end else begin
                    saved_bin <= rsp_bin;
                    update_state <= rsp_state;
                    update_mps <= rsp_mps;
                    phase <= UPDATE;
                end
            end
            UPDATE: if (update_ready) begin
                case (bin_select)
                    P_HEAD: if (saved_bin) finish_sub(4'd0); else decision(P_SHAPE, 9'd22);
                    P_SHAPE: if (saved_bin) decision(P_SMALL, 9'd23); else finish_sub(4'd1);
                    P_SMALL: finish_sub(saved_bin ? 4'd2 : 4'd3);
                    B_HEAD: if (saved_bin) decision(B_SHORT, 9'd37); else finish_sub(4'd0);
                    B_SHORT: if (saved_bin) decision(B_GROUP, 9'd38); else decision(B_SINGLE, 9'd39);
                    B_SINGLE: finish_sub(saved_bin ? 4'd2 : 4'd1);
                    B_GROUP: begin
                        b_large <= saved_bin;
                        if (saved_bin) decision(B_ESCAPE, 9'd39);
                        else decision(B_HIGH, 9'd39);
                    end
                    B_ESCAPE: if (saved_bin) decision(B_TOP, 9'd39); else decision(B_HIGH, 9'd39);
                    B_HIGH: begin high_bin <= saved_bin; decision(B_LOW, 9'd39); end
                    B_LOW: finish_sub((b_large ? 4'd7 : 4'd3) + {2'b00, high_bin, saved_bin});
                    B_TOP: finish_sub(saved_bin ? 4'd12 : 4'd11);
                    default: phase <= RESULT;
                endcase
            end
            RESULT: if (result_ready) phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
