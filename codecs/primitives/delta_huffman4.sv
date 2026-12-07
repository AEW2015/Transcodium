// Two complete tables. Their lengths can be signaled to HuffYUV or Ut Video.
module delta_huffman4 #(
    parameter int SHORT_DELTAS = 1,
    parameter int DESCENDING = 0
) (
    input  logic [31:0] deltas,
    input  logic [2:0]  symbols,
    output logic [39:0] token,
    output logic [6:0]  token_length
);
    logic [13:0] code [0:3];
    logic [19:0] upper_pair, lower_pair;
    logic [4:0] upper_length, lower_length;

    function automatic logic [13:0] encode_delta(input logic [7:0] delta);
        if (SHORT_DELTAS == 0)
            encode_delta = {4'd8, 2'b0, DESCENDING != 0 ? ~delta : delta};
        else begin
            // The code lengths are equal in both formats. Within each length,
            // HuffYUV assigns earlier codes to lower symbols, and Ut Video to higher symbols.
            case (delta)
                0:   encode_delta = {4'd1, 10'd1};
                1:   encode_delta = {4'd3, DESCENDING != 0 ? 10'd3 : 10'd2};
                255: encode_delta = {4'd3, DESCENDING != 0 ? 10'd2 : 10'd3};
                2:   encode_delta = {4'd9, DESCENDING != 0 ? 10'd127 : 10'd125};
                3:   encode_delta = {4'd9, 10'd126};
                254: encode_delta = {4'd9, DESCENDING != 0 ? 10'd125 : 10'd127};
                default: encode_delta = {4'd10, DESCENDING != 0 ? 10'd253 - {2'b0, delta} :
                                                               {2'b0, delta} - 10'd4};
            endcase
        end
    endfunction

    for (genvar symbol = 0; symbol < 4; symbol++) begin : encoder
        assign code[symbol] = symbols > 3'(symbol) ? encode_delta(deltas[8*symbol +: 8]) : '0;
    end
    assign upper_pair = (20'(code[0][9:0]) << code[1][13:10]) | 20'(code[1][9:0]);
    assign lower_pair = (20'(code[2][9:0]) << code[3][13:10]) | 20'(code[3][9:0]);
    assign upper_length = 5'(code[0][13:10]) + 5'(code[1][13:10]);
    assign lower_length = 5'(code[2][13:10]) + 5'(code[3][13:10]);
    assign token = (40'(upper_pair) << lower_length) | 40'(lower_pair);
    assign token_length = 7'(upper_length) + 7'(lower_length);
endmodule
