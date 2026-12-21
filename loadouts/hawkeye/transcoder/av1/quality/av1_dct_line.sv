// Shared staged butterfly for reference 16- and 32-point AV1 DCT and inverse DCT.
module av1_dct_line #(
    parameter int SIZE = 32,
    parameter bit INVERSE = 1'b0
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

    `include "av1_dct_schedule.svh"

    logic working, cos13;
    logic [STAGE_BITS-1:0] stage;
    value_t next_coeff [0:SIZE-1];

    function automatic value_t clip_butterfly(input value_t value);
        if (INVERSE && value < -20'sd32768) return -20'sd32768;
        if (INVERSE && value > 20'sd32767) return 20'sd32767;
        return value;
    endfunction

    function automatic operation_t line_operation(input logic [STAGE_BITS-1:0] schedule_stage,
                                                   input logic [ADDRESS_BITS-1:0] lane);
        if (SIZE == 32) return INVERSE ? INV_32[int'(schedule_stage)][int'(lane)] :
                                         FWD_32[int'(schedule_stage)][int'(lane)];
        return INVERSE ? INV_16[int'(schedule_stage)][int'(lane)] : FWD_16[int'(schedule_stage)][int'(lane)];
    endfunction

    function automatic logic signed [14:0] signed_weight(input logic [5:0] index, input bit negative, use_cos13);
        logic signed [14:0] cosine;
        cosine = use_cos13 ? 15'(COS_13[index]) : 15'(COS_12[index]);
        return negative ? -cosine : cosine;
    endfunction

    assign in_ready = !rst && !working && (!out_valid || out_ready);

    for (genvar lane = 0; lane < SIZE; ++lane) begin : butterflies
        value_t a, b;
        value_t a_source [0:STAGES-1], b_source [0:STAGES-1];
        operation_kind_t kind [0:STAGES-1];
        logic signed [14:0] weight_a12 [0:STAGES-1], weight_b12 [0:STAGES-1];
        logic signed [14:0] weight_a13 [0:STAGES-1], weight_b13 [0:STAGES-1];
        logic signed [14:0] weight_a, weight_b;
        logic signed [35:0] product_a, product_b, sum;

        // Select among the actual source lanes for this butterfly stage.
        // Each connection and cosine is constant before the stage mux.
        for (genvar step = 0; step < STAGES; ++step) begin : route_stage
            localparam operation_t OP = line_operation(STAGE_BITS'(step), ADDRESS_BITS'(lane));
            assign a_source[step] = out_coeff[ADDRESS_BITS'(OP.a)];
            assign b_source[step] = out_coeff[ADDRESS_BITS'(OP.b)];
            assign kind[step] = OP.kind;
            assign weight_a12[step] = signed_weight(OP.cos_a, OP.neg_a, 1'b0);
            assign weight_b12[step] = signed_weight(OP.cos_b, OP.neg_b, 1'b0);
            assign weight_a13[step] = signed_weight(OP.cos_a, OP.neg_a, 1'b1);
            assign weight_b13[step] = signed_weight(OP.cos_b, OP.neg_b, 1'b1);
        end
        assign a = a_source[stage];
        assign b = b_source[stage];
        assign weight_a = cos13 ? weight_a13[stage] : weight_a12[stage];
        assign weight_b = cos13 ? weight_b13[stage] : weight_b12[stage];
        assign product_a = a * weight_a;
        assign product_b = b * weight_b;
        assign sum = product_a + product_b;

        always_comb begin
            case (kind[stage])
                ADD: next_coeff[lane] = clip_butterfly(a + b);
                SUB: next_coeff[lane] = clip_butterfly(a - b);
                ROTATE: next_coeff[lane] = cos13 ? value_t'((sum + 36'sd4096) >>> 13) :
                                                           value_t'((sum + 36'sd2048) >>> 12);
                default: next_coeff[lane] = a;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            stage <= '0;
            working <= 1'b0;
            cos13 <= 1'b0;
            out_valid <= 1'b0;
        end else begin
            if (out_ready) out_valid <= 1'b0;
            if (in_ready && in_valid) begin
                out_coeff <= in_samples;
                cos13 <= in_cos13;
                stage <= '0;
                working <= 1'b1;
            end else if (working) begin
                out_coeff <= next_coeff;
                if (stage == LAST_STAGE) begin
                    working <= 1'b0;
                    out_valid <= 1'b1;
                end else begin
                    stage <= stage + 1'b1;
                end
            end
        end
    end
endmodule
