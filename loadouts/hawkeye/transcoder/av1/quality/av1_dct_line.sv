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
    localparam logic [3:0] LAST_STAGE = SIZE == 32 ? 4'd8 : 4'd6;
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
    logic [3:0] stage;
    value_t next_coeff [0:SIZE-1];

    function automatic value_t clip_butterfly(input value_t value);
        if (INVERSE && value < -20'sd32768) return -20'sd32768;
        if (INVERSE && value > 20'sd32767) return 20'sd32767;
        return value;
    endfunction

    assign in_ready = !rst && !working && (!out_valid || out_ready);

    for (genvar lane = 0; lane < SIZE; ++lane) begin : butterflies
        operation_t current;
        value_t a, b;
        logic signed [14:0] unsigned_weight_a, unsigned_weight_b, weight_a, weight_b;
        logic signed [35:0] product_a, product_b, sum;

        if (SIZE == 32) begin : luma_schedule
            assign current = INVERSE ? INV_32[stage][lane] : FWD_32[stage][lane];
        end else begin : chroma_schedule
            assign current = INVERSE ? INV_16[stage[2:0]][lane] : FWD_16[stage[2:0]][lane];
        end
        assign a = out_coeff[ADDRESS_BITS'(current.a)];
        assign b = out_coeff[ADDRESS_BITS'(current.b)];
        assign unsigned_weight_a = cos13 ? COS_13[current.cos_a] : COS_12[current.cos_a];
        assign unsigned_weight_b = cos13 ? COS_13[current.cos_b] : COS_12[current.cos_b];
        assign weight_a = current.neg_a ? -unsigned_weight_a : unsigned_weight_a;
        assign weight_b = current.neg_b ? -unsigned_weight_b : unsigned_weight_b;
        assign product_a = a * weight_a;
        assign product_b = b * weight_b;
        assign sum = product_a + product_b;

        always_comb begin
            case (current.kind)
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
                    stage <= stage + 4'd1;
                end
            end
        end
    end
endmodule
