// Four forward transform vectors share one staged butterfly datapath.
// Carry each vector's cosine mode with its slot through the registered stage.
module av1_fdct_interleaved_line #(
    parameter int SIZE = 32
) (
    input  logic        clk, rst,
    input  logic        in_valid,
    output logic        in_ready,
    input  logic        in_cos13,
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

    // The shared lookup also holds the inverse transform schedules.
    // verilator lint_off UNUSEDPARAM
    `include "av1_dct_schedule.svh"
    // verilator lint_on UNUSEDPARAM

    typedef enum logic [1:0] {LOAD, RUN, DRAIN} phase_t;
    phase_t phase;
    slot_t load_slot, issue_slot, drain_slot;
    slot_t selected_slot, operand_slot, result_slot;
    logic [STAGE_BITS-1:0] issue_stage, selected_stage;
    logic final_issue, issue_valid, all_issued;
    logic selected_valid, selected_last, operand_valid, operand_last, result_valid, result_last;
    logic [3:0] slot_cos13;
    logic selected_cos13, operand_cos13, result_cos13;

    assign in_ready = !rst && phase == LOAD;
    assign out_valid = !rst && phase == DRAIN;
    assign issue_valid = phase == RUN && !all_issued;
    assign final_issue = (&issue_slot) && issue_stage == LAST_STAGE;

    function automatic operation_t line_operation(input logic [STAGE_BITS-1:0] schedule_stage,
                                                   input logic [ADDRESS_BITS-1:0] lane);
        if (SIZE == 32) return FWD_32[int'(schedule_stage)][int'(lane)];
        return FWD_16[int'(schedule_stage)][int'(lane)];
    endfunction

    function automatic logic signed [14:0] signed_weight(input logic [5:0] index, input bit negative, use_cos13);
        logic signed [14:0] cosine;
        cosine = use_cos13 ? 15'(COS_13[index]) : 15'(COS_12[index]);
        return negative ? -cosine : cosine;
    endfunction

    value_t selected_vector [0:SIZE-1], writeback [0:SIZE-1];

    for (genvar lane = 0; lane < SIZE; ++lane) begin : butterflies
        value_t coefficients [0:3];
        value_t a_source [0:STAGES-1], b_source [0:STAGES-1];
        operation_kind_t kind [0:STAGES-1];
        logic signed [14:0] weight_a12 [0:STAGES-1], weight_b12 [0:STAGES-1];
        logic signed [14:0] weight_a13 [0:STAGES-1], weight_b13 [0:STAGES-1];
        value_t operand_a, operand_b;
        logic signed [14:0] operand_weight_a, operand_weight_b;
        operation_kind_t operand_kind, result_kind;
        logic signed [35:0] product_a, product_b, result_sum;
        value_t result_linear;

        // Isolate the local slot mux from the following cross-lane stage mux.
        always_ff @(posedge clk) begin
            if (issue_valid) selected_vector[lane] <= coefficients[issue_slot];
        end
        assign out_coeff[lane] = coefficients[drain_slot];

        // Operands and weights are constant at each stage's route input.
        for (genvar step = 0; step < STAGES; ++step) begin : route_stage
            localparam operation_t OP = line_operation(STAGE_BITS'(step), ADDRESS_BITS'(lane));
            assign a_source[step] = selected_vector[ADDRESS_BITS'(OP.a)];
            assign b_source[step] = selected_vector[ADDRESS_BITS'(OP.b)];
            assign kind[step] = OP.kind;
            assign weight_a12[step] = signed_weight(OP.cos_a, OP.neg_a, 1'b0);
            assign weight_b12[step] = signed_weight(OP.cos_b, OP.neg_b, 1'b0);
            assign weight_a13[step] = signed_weight(OP.cos_a, OP.neg_a, 1'b1);
            assign weight_b13[step] = signed_weight(OP.cos_b, OP.neg_b, 1'b1);
        end

        always_ff @(posedge clk) begin
            if (selected_valid) begin
                operand_a <= a_source[selected_stage];
                operand_b <= b_source[selected_stage];
                operand_kind <= kind[selected_stage];
                operand_weight_a <= selected_cos13 ? weight_a13[selected_stage] : weight_a12[selected_stage];
                operand_weight_b <= selected_cos13 ? weight_b13[selected_stage] : weight_b12[selected_stage];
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
                ROTATE: writeback[lane] = result_cos13 ? value_t'((result_sum + 36'sd4096) >>> 13) :
                                                         value_t'((result_sum + 36'sd2048) >>> 12);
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
            selected_valid <= 1'b0;
            operand_valid <= 1'b0;
            result_valid <= 1'b0;
        end else begin
            selected_valid <= issue_valid;
            operand_valid <= selected_valid;
            result_valid <= operand_valid;
            if (issue_valid) begin
                selected_slot <= issue_slot;
                selected_cos13 <= slot_cos13[issue_slot];
                selected_stage <= issue_stage;
                selected_last <= final_issue;
                issue_slot <= issue_slot + 2'd1;
                if (final_issue) all_issued <= 1'b1;
                else if (&issue_slot) issue_stage <= issue_stage + 1'b1;
            end
            if (selected_valid) begin
                operand_slot <= selected_slot;
                operand_cos13 <= selected_cos13;
                operand_last <= selected_last;
            end
            if (operand_valid) begin
                result_slot <= operand_slot;
                result_cos13 <= operand_cos13;
                result_last <= operand_last;
            end
            if (result_valid && result_last) phase <= DRAIN;
            if (in_valid && in_ready) begin
                slot_cos13[load_slot] <= in_cos13;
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
