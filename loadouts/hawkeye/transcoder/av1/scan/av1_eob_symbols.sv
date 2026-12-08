// End-of-block entropy requests for nonempty square DCT_DCT transform blocks.
module av1_eob_symbols #(
    parameter int SIZE = 32
) (
    input  logic clk, rst,
    input  logic in_valid,
    output logic in_ready,
    input  logic [10:0] in_eob,
    input  logic in_chroma,
    output logic symbol_valid,
    input  logic symbol_ready,
    output logic [1:0] symbol_kind,
    output logic [3:0] symbol_value, symbol_alphabet, symbol_context,
    output logic symbol_chroma, symbol_last
);
    typedef enum logic [1:0] {FLAG, EXTRA, BYPASS, INVALID} symbol_kind_t;
    localparam logic [3:0] FLAG_ALPHABET = SIZE == 32 ? 4'd11 : 4'd9;
    logic [3:0] offset_bits, input_bits, position, group_index;
    logic [8:0] offset, input_offset;
    logic [10:0] group_start;

    assign in_ready = !symbol_valid && !rst;

    always_comb begin
        // The group for eob > 2 starts at the highest power of two below eob, plus one.
        group_start = in_eob;
        input_bits = 0;
        group_index = (in_eob == 2) ? 4'd1 : 4'd0;
        for (int power = 1; power <= 9; power++) begin
            if (in_eob > (11'd1 << power)) begin
                group_start = (11'd1 << power) + 11'd1;
                input_bits = 4'(power);
                group_index = 4'(power + 1);
            end
        end
        input_offset = 9'(in_eob - group_start);
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            symbol_valid <= 1'b0;
        end else if (in_valid && in_ready && in_eob != 0) begin
            symbol_valid <= 1'b1;
            symbol_kind <= (in_eob <= 11'(SIZE*SIZE)) ? FLAG : INVALID;
            symbol_value <= group_index;
            symbol_alphabet <= FLAG_ALPHABET;
            symbol_context <= 4'd0;
            symbol_chroma <= in_chroma;
            symbol_last <= input_bits == 0 || in_eob > 11'(SIZE*SIZE);
            offset_bits <= input_bits;
            offset <= input_offset;
            position <= input_bits - 4'd1;
        end else if (symbol_valid && symbol_ready) begin
            if (symbol_last) begin
                symbol_valid <= 1'b0;
            end else begin
                symbol_kind <= symbol_kind == FLAG ? EXTRA : BYPASS;
                symbol_value <= {3'd0, offset[position]};
                symbol_alphabet <= 4'd2;
                symbol_context <= (symbol_kind == FLAG) ? offset_bits - 4'd1 : 4'd0;
                symbol_last <= position == 0;
                position <= position - 4'd1;
            end
        end
    end
endmodule
