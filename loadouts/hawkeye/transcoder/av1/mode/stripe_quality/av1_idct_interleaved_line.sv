// Four independent inverse DCT vectors share a three-register butterfly.
// Each slot is written back before its next stage is issued four clocks later.
module av1_idct_interleaved_line #(
    parameter int SIZE = 32
) (
    input  logic        clk, rst,
    input  logic        in_valid,
    output logic        in_ready,
    input  logic signed [19:0] in_samples [0:SIZE-1],
    output logic        out_valid,
    input  logic        out_ready,
    output logic signed [19:0] out_coeff [0:SIZE-1]
);
    localparam int ADDRESS_BITS = $clog2(SIZE);
    localparam int STAGES = SIZE == 32 ? 9 : 7;
    localparam int STAGE_BITS = $clog2(STAGES);
    localparam logic [STAGE_BITS-1:0] LAST_STAGE = STAGE_BITS'(STAGES - 1);
    typedef logic [1:0] slot_t;
    typedef logic signed [19:0] value_t;
    typedef enum logic [1:0] {COPY, ADD, SUB, ROTATE} operation_kind_t;
    typedef struct packed {
        operation_kind_t kind;
        logic [4:0] a, b;
        logic neg_a;
        logic [5:0] cos_a;
        logic neg_b;
        logic [5:0] cos_b;
    } operation_t;

    // The shared lookup also holds the untouched forward transform schedules.
    // verilator lint_off UNUSEDPARAM
    `include "av1_dct_schedule.svh"
    // verilator lint_on UNUSEDPARAM

    typedef enum logic [1:0] {LOAD, RUN, DRAIN} phase_t;
    phase_t phase;
    slot_t load_slot, issue_slot, drain_slot;
    slot_t operand_slot, result_slot;
    logic [STAGE_BITS-1:0] issue_stage;
    logic final_issue, issue_valid, all_issued;
    logic operand_valid, operand_last, result_valid, result_last;

    assign in_ready = !rst && phase == LOAD;
    assign out_valid = !rst && phase == DRAIN;
    assign issue_valid = phase == RUN && !all_issued;
    assign final_issue = (&issue_slot) && issue_stage == LAST_STAGE;

    function automatic operation_t line_operation(input logic [STAGE_BITS-1:0] schedule_stage,
                                                   input logic [ADDRESS_BITS-1:0] lane);
        if (SIZE == 32) return INV_32[int'(schedule_stage)][int'(lane)];
        return INV_16[int'(schedule_stage)][int'(lane)];
    endfunction

    function automatic logic signed [14:0] signed_weight(input logic [5:0] index, input bit negative);
        logic signed [14:0] cosine;
        cosine = 15'(COS_12[index]);
        return negative ? -cosine : cosine;
    endfunction

    function automatic value_t clip_butterfly(input value_t value);
        if (value < -20'sd32768) return -20'sd32768;
        if (value > 20'sd32767) return 20'sd32767;
        return value;
    endfunction

    value_t active_vector [0:SIZE-1], writeback [0:SIZE-1];

    for (genvar lane = 0; lane < SIZE; ++lane) begin : butterflies
        value_t coefficients [0:3];
        value_t a_source [0:STAGES-1], b_source [0:STAGES-1];
        operation_kind_t kind [0:STAGES-1];
        logic signed [14:0] weight_a [0:STAGES-1], weight_b [0:STAGES-1];
        value_t operand_a, operand_b;
        logic signed [14:0] operand_weight_a, operand_weight_b;
        operation_kind_t operand_kind, result_kind;
        logic signed [35:0] product_a, product_b, result_sum;
        value_t result_linear;

        assign active_vector[lane] = coefficients[issue_slot];
        assign out_coeff[lane] = coefficients[drain_slot];

        // Operands and weights are constant at each stage's route input.
        for (genvar step = 0; step < STAGES; ++step) begin : route_stage
            localparam operation_t OP = line_operation(STAGE_BITS'(step), ADDRESS_BITS'(lane));
            assign a_source[step] = active_vector[ADDRESS_BITS'(OP.a)];
            assign b_source[step] = active_vector[ADDRESS_BITS'(OP.b)];
            assign kind[step] = OP.kind;
            assign weight_a[step] = signed_weight(OP.cos_a, OP.neg_a);
            assign weight_b[step] = signed_weight(OP.cos_b, OP.neg_b);
        end

        always_ff @(posedge clk) begin
            if (issue_valid) begin
                operand_a <= a_source[issue_stage];
                operand_b <= b_source[issue_stage];
                operand_kind <= kind[issue_stage];
                operand_weight_a <= weight_a[issue_stage];
                operand_weight_b <= weight_b[issue_stage];
            end
        end

        assign product_a = operand_a * operand_weight_a;
        assign product_b = operand_b * operand_weight_b;

        always_ff @(posedge clk) begin
            if (operand_valid) begin
                result_kind <= operand_kind;
                result_sum <= product_a + product_b;
                case (operand_kind)
                    ADD: result_linear <= operand_a + operand_b;
                    SUB: result_linear <= operand_a - operand_b;
                    default: result_linear <= operand_a;
                endcase
            end
        end

        always_comb begin
            case (result_kind)
                ADD, SUB: writeback[lane] = clip_butterfly(result_linear);
                ROTATE: writeback[lane] = value_t'((result_sum + 36'sd2048) >>> 12);
                default: writeback[lane] = result_linear;
            endcase
        end

        always_ff @(posedge clk) begin
            if (in_valid && in_ready) coefficients[load_slot] <= in_samples[lane];
            else if (result_valid) coefficients[result_slot] <= writeback[lane];
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= LOAD;
            load_slot <= '0;
            issue_slot <= '0;
            drain_slot <= '0;
            issue_stage <= '0;
            all_issued <= 1'b0;
            operand_valid <= 1'b0;
            result_valid <= 1'b0;
        end else begin
            operand_valid <= issue_valid;
            result_valid <= operand_valid;
            if (issue_valid) begin
                operand_slot <= issue_slot;
                operand_last <= final_issue;
                issue_slot <= issue_slot + 2'd1;
                if (final_issue) all_issued <= 1'b1;
                else if (&issue_slot) issue_stage <= issue_stage + 1'b1;
            end
            if (operand_valid) begin
                result_slot <= operand_slot;
                result_last <= operand_last;
            end
            if (result_valid && result_last) phase <= DRAIN;
            if (in_valid && in_ready) begin
                load_slot <= load_slot + 2'd1;
                if (&load_slot) phase <= RUN;
            end
            if (out_valid && out_ready) begin
                drain_slot <= drain_slot + 2'd1;
                if (&drain_slot) begin
                    phase <= LOAD;
                    issue_stage <= '0;
                    all_issued <= 1'b0;
                end
            end
        end
    end
endmodule
