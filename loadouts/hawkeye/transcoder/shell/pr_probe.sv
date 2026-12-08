module hawkeye_pr_probe (
    input  logic        clk_125m,
    output logic [15:0] observed
);
    logic [3:0] startup = '0;
    logic [15:0] input_word = '0;
    logic [15:0] result;
    wire reset = !(&startup);

    always_ff @(posedge clk_125m) begin
        if (reset)
            startup <= startup + 1'b1;
        if (reset) begin
            input_word <= '0;
            observed <= '0;
        end else begin
            input_word <= input_word + 1'b1;
            observed <= result;
        end
    end

    persona_a slot (.clk(clk_125m), .reset(reset), .data_in(input_word), .data_out(result));
endmodule

module persona_a (
    input  logic        clk,
    input  logic        reset,
    input  logic [15:0] data_in,
    output logic [15:0] data_out
);
    always_ff @(posedge clk)
        data_out <= reset ? '0 : data_in + 16'hc53a;
endmodule

module persona_b (
    input  logic        clk,
    input  logic        reset,
    input  logic [15:0] data_in,
    output logic [15:0] data_out
);
    always_ff @(posedge clk)
        data_out <= reset ? '0 : data_in ^ 16'h5ac3;
endmodule
