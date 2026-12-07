// Append right-aligned tokens MSB first. Output full or zero-padded 32-bit words.
module msb_word_packer #(
    parameter int TOKEN_BITS = 40,
    localparam int RESERVOIR_BITS = TOKEN_BITS + 32,
    localparam int COUNT_BITS = $clog2(RESERVOIR_BITS + 1)
) (
    input  logic                  clk, rst,
    input  logic                  in_valid,
    output logic                  in_ready,
    input  logic [TOKEN_BITS-1:0] in_bits,
    input  logic [COUNT_BITS-1:0] in_count,
    input  logic                  in_last,
    output logic                  out_valid,
    input  logic                  out_ready,
    output logic [31:0]           out_word,
    output logic                  out_last
);
    logic closing, pop, append;
    logic [RESERVOIR_BITS-1:0] reservoir, remaining_mask;
    logic [COUNT_BITS-1:0] count, after_pop;

    assign out_valid = !rst && (count >= 32 || (closing && count != 0));
    assign out_last = out_valid && closing && count <= 32;
    assign out_word = count >= 32 ? 32'(reservoir >> (count - COUNT_BITS'(32))) :
                                    32'(reservoir << (COUNT_BITS'(32) - count));
    assign pop = out_valid && out_ready;
    assign after_pop = pop ? (count >= 32 ? count - COUNT_BITS'(32) : '0) : count;
    assign remaining_mask = (RESERVOIR_BITS'(1) << after_pop) - RESERVOIR_BITS'(1);
    assign in_ready = !rst && !closing && after_pop <= 32;
    assign append = in_valid && in_ready;

    always_ff @(posedge clk) begin
        if (rst) begin
            count <= 0;
            reservoir <= 0;
            closing <= 0;
        end else if (append) begin
            reservoir <= ((reservoir & remaining_mask) << in_count) | RESERVOIR_BITS'(in_bits);
            count <= after_pop + in_count;
            closing <= in_last;
        end else if (pop) begin
            reservoir <= reservoir & remaining_mask;
            count <= after_pop;
            if (out_last) closing <= 0;
        end
    end
endmodule
