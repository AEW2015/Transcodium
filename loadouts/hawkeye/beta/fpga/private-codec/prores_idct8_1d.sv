// Eight inputs per beat. Symmetric DCT rows share their even and odd products.
// Each signed 16x16 product fits in 32 bits. Subsequent 32-bit additions
// reproduce the reference's modulo-2^32 accumulation before arithmetic shift.
module p4v2_prores_idct8_1d #(
    parameter int SHIFT = 15
) (
    input  logic clk, rst,
    input  logic in_valid,
    output logic in_ready,
    input  logic [127:0] in_values,
    output logic out_valid,
    input  logic out_ready,
    output logic [127:0] out_values
);
    localparam logic signed [31:0] ROUND = 32'sd1 << (SHIFT - 1);
    logic product_valid, pair_valid, sum_valid, result_valid;
    logic advance;

    assign out_valid = !rst && result_valid;
    assign advance = !result_valid || out_ready;
    assign in_ready = !rst && advance;

    // Fixed-point cosine reference shared by the horizontal and vertical passes.
    function automatic logic signed [15:0] coefficient(input int x, k);
        int phase;
        logic signed [15:0] weight;
        begin
            phase = ((2*x + 1) * k) & 31;
            if (phase > 16) phase = 32 - phase;
            case (phase > 8 ? 16 - phase : phase)
                0: weight = 16'sd23170;
                1: weight = 16'sd22725;
                2: weight = 16'sd21407;
                3: weight = 16'sd19265;
                4: weight = 16'sd16384;
                5: weight = 16'sd12873;
                6: weight = 16'sd8867;
                7: weight = 16'sd4520;
                default: weight = 0;
            endcase
            coefficient = k == 0 ? 16'sd16384 : (phase > 8 ? -weight : weight);
        end
    endfunction

    always_ff @(posedge clk) begin
        if (rst) begin
            product_valid <= 1'b0;
            pair_valid <= 1'b0;
            sum_valid <= 1'b0;
            result_valid <= 1'b0;
        end else if (advance) begin
            product_valid <= in_valid;
            pair_valid <= product_valid;
            sum_valid <= pair_valid;
            result_valid <= sum_valid;
        end
    end

    for (genvar x = 0; x < 4; x++) begin : symmetric_position
        logic signed [31:0] products [8];
        logic signed [31:0] pairs [4];
        logic signed [31:0] even_sum, odd_sum;
        for (genvar k = 0; k < 8; k++) begin : input_frequency
            localparam logic signed [15:0] WEIGHT = coefficient(x, k);
            always_ff @(posedge clk)
                if (advance) products[k] <= $signed(in_values[16*k +: 16]) * WEIGHT;
        end
        always_ff @(posedge clk) begin
            if (advance) begin
                pairs[0] <= products[0] + products[2];
                pairs[1] <= products[4] + products[6];
                pairs[2] <= products[1] + products[3];
                pairs[3] <= products[5] + products[7];
                even_sum <= pairs[0] + pairs[1] + ROUND;
                odd_sum <= pairs[2] + pairs[3];
                out_values[16*x +: 16] <= 16'((even_sum + odd_sum) >>> SHIFT);
                out_values[16*(7-x) +: 16] <= 16'((even_sum - odd_sum) >>> SHIFT);
            end
        end
    end
endmodule
