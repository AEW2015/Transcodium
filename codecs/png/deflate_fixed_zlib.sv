// One final fixed-Huffman DEFLATE block, wrapped in zlib.
// The optional LZ77 path uses distance one for repeated bytes.
module deflate_fixed_zlib #(
    parameter int RUN_MATCH = 1
) (
    input  logic       clk, rst,
    input  logic       start_valid,
    output logic       start_ready,
    input  logic       source_valid,
    output logic       source_ready,
    input  logic [7:0] source_data,
    input  logic       source_last,
    output logic       out_valid,
    input  logic       out_ready,
    output logic [7:0] out_data,
    output logic       out_last
);
    typedef enum logic [3:0] {IDLE, ZLIB_HEADER, BLOCK_HEADER, INPUT_BYTE, CLASSIFY,
                              RUN_TOKEN, LITERAL_TOKEN, END_TOKEN, DRAIN, ADLER} state_t;
    state_t state;
    logic [31:0] reservoir;
    logic [5:0] bit_count;
    logic [15:0] adler_a, adler_b;
    logic [16:0] sum_a, sum_b;
    logic [15:0] next_a, next_b;
    logic [1:0] output_index;
    logic [7:0] previous, pending;
    logic have_previous, pending_last, literal_after_run;
    logic [8:0] run_length, symbol, length_base, symbol_base, length_delta, length_extra;
    logic [3:0] extra_count, huffman_width;
    logic [8:0] code_bits;
    logic [12:0] huffman;
    logic [31:0] token_bits;
    logic [5:0] token_count;
    logic token_valid, token_ready, body_valid;

    function automatic logic [12:0] fixed_code(input logic [8:0] value);
        logic [8:0] canonical, reversed;
        logic [3:0] count;
        if (value < 144) begin
            canonical = value + 9'h030;
            count = 8;
        end else if (value < 256) begin
            canonical = value - 9'd144 + 9'h190;
            count = 9;
        end else if (value < 280) begin
            canonical = value - 9'd256;
            count = 7;
        end else begin
            canonical = value - 9'd280 + 9'h0c0;
            count = 8;
        end
        reversed = 0;
        for (int index = 0; index < 9; index++)
            if (index < int'(count))
                reversed = (reversed << 1) | {8'd0, canonical[index]};
        fixed_code = {count, reversed};
    endfunction

    assign start_ready = !rst && state == IDLE;
    assign source_ready = !rst && state == INPUT_BYTE;
    assign token_ready = bit_count < 8;
    assign body_valid = bit_count >= 8 || (state == DRAIN && bit_count != 0);
    assign out_valid = !rst && (state == ZLIB_HEADER || state == ADLER || body_valid);
    assign out_last = out_valid && state == ADLER && output_index == 3;
    assign sum_a = {1'b0, adler_a} + {9'd0, source_data};
    assign next_a = sum_a >= 17'd65521 ? 16'(sum_a - 17'd65521) : sum_a[15:0];
    assign sum_b = {1'b0, adler_b} + {1'b0, next_a};
    assign next_b = sum_b >= 17'd65521 ? 16'(sum_b - 17'd65521) : sum_b[15:0];

    always_comb begin
        out_data = reservoir[7:0];
        if (state == ZLIB_HEADER)
            out_data = output_index == 0 ? 8'h78 : 8'h01;
        else if (state == ADLER) begin
            case (output_index)
                0: out_data = adler_b[15:8];
                1: out_data = adler_b[7:0];
                2: out_data = adler_a[15:8];
                3: out_data = adler_a[7:0];
            endcase
        end
    end

    always_comb begin
        if (run_length <= 10) begin
            length_base = 3;
            symbol_base = 257;
            extra_count = 0;
        end else if (run_length <= 18) begin
            length_base = 11;
            symbol_base = 265;
            extra_count = 1;
        end else if (run_length <= 34) begin
            length_base = 19;
            symbol_base = 269;
            extra_count = 2;
        end else if (run_length <= 66) begin
            length_base = 35;
            symbol_base = 273;
            extra_count = 3;
        end else if (run_length <= 130) begin
            length_base = 67;
            symbol_base = 277;
            extra_count = 4;
        end else if (run_length <= 257) begin
            length_base = 131;
            symbol_base = 281;
            extra_count = 5;
        end else begin
            length_base = 258;
            symbol_base = 285;
            extra_count = 0;
        end
        length_delta = run_length - length_base;
        length_extra = length_delta & ((9'd1 << extra_count) - 9'd1);
        if (state == RUN_TOKEN)
            symbol = run_length >= 3 ? symbol_base + (length_delta >> extra_count) : {1'b0, previous};
        else if (state == END_TOKEN)
            symbol = 256;
        else
            symbol = {1'b0, pending};
        huffman = fixed_code(symbol);
        huffman_width = huffman[12:9];
        code_bits = huffman[8:0];
        token_valid = state == BLOCK_HEADER || state == RUN_TOKEN ||
                      state == LITERAL_TOKEN || state == END_TOKEN;
        token_count = {2'd0, huffman_width};
        token_bits = {23'd0, code_bits};
        if (state == BLOCK_HEADER) begin
            token_count = 3;
            token_bits = 3;  // BFINAL=1, BTYPE=01, sent from the low bit.
        end else if (state == RUN_TOKEN && run_length >= 3) begin
            // Fixed distance code 0 denotes distance one and contributes five zero bits.
            token_count = {2'd0, huffman_width} + {2'd0, extra_count} + 6'd5;
            token_bits = {23'd0, code_bits} | (32'(length_extra) << huffman_width);
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            bit_count <= 0;
        end else begin
            if (body_valid && out_ready) begin
                reservoir <= reservoir >> 8;
                bit_count <= bit_count >= 8 ? bit_count - 6'd8 : 6'd0;
            end else if (token_valid && token_ready) begin
                reservoir <= reservoir | (token_bits << bit_count);
                bit_count <= bit_count + token_count;
            end
            case (state)
                IDLE: if (start_valid) begin
                    reservoir <= 0;
                    bit_count <= 0;
                    output_index <= 0;
                    have_previous <= 0;
                    run_length <= 0;
                    adler_a <= 1;
                    adler_b <= 0;
                    state <= ZLIB_HEADER;
                end
                ZLIB_HEADER: if (out_ready) begin
                    output_index <= output_index + 2'd1;
                    if (output_index == 1)
                        state <= BLOCK_HEADER;
                end
                BLOCK_HEADER: if (token_ready) state <= INPUT_BYTE;
                INPUT_BYTE: if (source_valid) begin
                    pending <= source_data;
                    pending_last <= source_last;
                    adler_a <= next_a;
                    adler_b <= next_b;
                    state <= CLASSIFY;
                end
                CLASSIFY: begin
                    if (RUN_MATCH != 0 && have_previous && pending == previous) begin
                        run_length <= run_length + 9'd1;
                        if (pending_last || run_length == 257) begin
                            literal_after_run <= 0;
                            state <= RUN_TOKEN;
                        end else
                            state <= INPUT_BYTE;
                    end else if (run_length != 0) begin
                        literal_after_run <= 1;
                        state <= RUN_TOKEN;
                    end else
                        state <= LITERAL_TOKEN;
                end
                RUN_TOKEN: if (token_ready) begin
                    if (run_length == 2)
                        run_length <= 1;
                    else begin
                        run_length <= 0;
                        state <= literal_after_run ? LITERAL_TOKEN :
                                 pending_last ? END_TOKEN : INPUT_BYTE;
                    end
                end
                LITERAL_TOKEN: if (token_ready) begin
                    previous <= pending;
                    have_previous <= 1;
                    state <= pending_last ? END_TOKEN : INPUT_BYTE;
                end
                END_TOKEN: if (token_ready) state <= DRAIN;
                DRAIN: if (bit_count == 0 || (bit_count <= 8 && out_ready)) begin
                    output_index <= 0;
                    state <= ADLER;
                end
                ADLER: if (out_ready) begin
                    if (out_last)
                        state <= IDLE;
                    else
                        output_index <= output_index + 2'd1;
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
