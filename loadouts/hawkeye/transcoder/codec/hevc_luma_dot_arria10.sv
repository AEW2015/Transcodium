// Two adjacent horizontal HEVC luma predictions from nine extended samples.
// Results are signed, unrounded and arrive four clocks after the input.
module hevc_luma_dot_arria10 (
    input  logic               clk,
    input  logic         [1:0] phase,
    input  logic        [71:0] pixels,
    output logic signed [31:0] dot_a,
    output logic signed [31:0] dot_b
);
    import hevc_luma_coefficients::coefficient;

    logic signed [16:0] product_a [8], product_b [8];
    logic signed [17:0] pair_a [4], pair_b [4];
    logic signed [18:0] half_a [2], half_b [2];
    logic signed [19:0] sum_a, sum_b;

    for (genvar tap = 0; tap < 8; tap++) begin : products
        logic signed [7:0] weight;
        assign weight = coefficient(phase, tap);
        always_ff @(posedge clk) begin
            product_a[tap] <= $signed({1'b0, pixels[8*tap +: 8]}) * weight;
            product_b[tap] <= $signed({1'b0, pixels[8*(tap + 1) +: 8]}) * weight;
        end
    end

    for (genvar pair = 0; pair < 4; pair++) begin : pairs
        always_ff @(posedge clk) begin
            pair_a[pair] <= 18'(product_a[2*pair]) + 18'(product_a[2*pair + 1]);
            pair_b[pair] <= 18'(product_b[2*pair]) + 18'(product_b[2*pair + 1]);
        end
    end

    for (genvar half = 0; half < 2; half++) begin : halves
        always_ff @(posedge clk) begin
            half_a[half] <= 19'(pair_a[2*half]) + 19'(pair_a[2*half + 1]);
            half_b[half] <= 19'(pair_b[2*half]) + 19'(pair_b[2*half + 1]);
        end
    end

    always_ff @(posedge clk) begin
        sum_a <= 20'(half_a[0]) + 20'(half_a[1]);
        sum_b <= 20'(half_b[0]) + 20'(half_b[1]);
    end

    assign dot_a = 32'(sum_a);
    assign dot_b = 32'(sum_b);
endmodule
