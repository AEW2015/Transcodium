// HuffYUV v2, progressive 8-bit 4:2:2, left predictor and out-of-band Huffman lengths.
module huffyuv_yuv422_encoder #(
    parameter int SHORT_DELTAS = 1
) (
    input  logic        clk, rst,
    input  logic        frame_valid,
    output logic        frame_ready,
    input  logic [31:0] pairs_per_frame,
    input  logic        pair_valid,
    output logic        pair_ready,
    input  logic [31:0] pair_yuyv,
    output logic        word_valid,
    input  logic        word_ready,
    output logic [31:0] word_data,
    output logic        word_last
);
    localparam int RESERVOIR_BITS = 72;
    typedef enum logic [2:0] {IDLE, SEED, PREFIX, BODY, DRAIN} state_t;
    state_t state;
    logic [31:0] remaining_pairs, prefix_word;
    logic [7:0] past_y, past_u, past_v;
    logic [7:0] y_even, u, y_odd, v;
    logic [7:0] deltas [0:3];
    logic [13:0] code [0:3];
    logic [39:0] token;
    logic [6:0] token_length;
    logic [RESERVOIR_BITS-1:0] reservoir, remaining_mask;
    logic [6:0] count, after_pop;
    logic body_pop, append_token;

    function automatic logic [13:0] encode_delta(input logic [7:0] delta);
        if (SHORT_DELTAS == 0)
            encode_delta = {4'd8, 2'b0, delta};
        else begin
            // Canonical HuffYUV ordering assigns the longest codes first.
            case (delta)
                0:   encode_delta = {4'd1, 10'd1};
                1:   encode_delta = {4'd3, 10'd2};
                255: encode_delta = {4'd3, 10'd3};
                2:   encode_delta = {4'd9, 10'd125};
                3:   encode_delta = {4'd9, 10'd126};
                254: encode_delta = {4'd9, 10'd127};
                default: encode_delta = {4'd10, ({2'b0, delta} - 10'd4)};
            endcase
        end
    endfunction

    assign {v, y_odd, u, y_even} = pair_yuyv;
    assign deltas[0] = y_even - past_y;
    assign deltas[1] = u - past_u;
    assign deltas[2] = y_odd - y_even;
    assign deltas[3] = v - past_v;
    for (genvar symbol = 0; symbol < 4; symbol++) begin : encoder
        assign code[symbol] = encode_delta(deltas[symbol]);
    end

    always_comb begin
        token = 0;
        token_length = 0;
        for (int symbol = 0; symbol < 4; symbol++) begin
            token = (token << code[symbol][13:10]) | {30'b0, code[symbol][9:0]};
            token_length = token_length + 7'(code[symbol][13:10]);
        end
    end

    assign frame_ready = !rst && state == IDLE && pairs_per_frame != 0;
    assign word_valid = !rst && (state == PREFIX || (state == BODY && count >= 32) || state == DRAIN);
    assign word_last = word_valid && (state == PREFIX ? remaining_pairs == 0 : state == DRAIN && count <= 32);
    assign word_data = state == PREFIX ? prefix_word : count >= 32 ?
                       32'(reservoir >> (count - 7'd32)) : 32'(reservoir << (7'd32 - count));
    assign body_pop = word_valid && word_ready && state != PREFIX;
    assign after_pop = body_pop ? (count >= 32 ? count - 7'd32 : 7'd0) : count;
    assign remaining_mask = (RESERVOIR_BITS'(1) << after_pop) - RESERVOIR_BITS'(1);
    assign pair_ready = !rst && (state == SEED || (state == BODY && after_pop <= 7'(RESERVOIR_BITS - 40)));
    assign append_token = state == BODY && pair_valid && pair_ready;

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            count <= 0;
            reservoir <= 0;
        end else begin
            if (pair_valid && pair_ready) begin
                past_y <= y_odd;
                past_u <= u;
                past_v <= v;
                remaining_pairs <= remaining_pairs - 1'b1;
            end
            if (append_token) begin
                reservoir <= ((reservoir & remaining_mask) << token_length) | RESERVOIR_BITS'(token);
                count <= after_pop + token_length;
            end else if (body_pop) begin
                reservoir <= reservoir & remaining_mask;
                count <= after_pop;
            end
            case (state)
                IDLE: if (frame_valid && frame_ready) begin
                    remaining_pairs <= pairs_per_frame;
                    count <= 0;
                    reservoir <= 0;
                    state <= SEED;
                end
                SEED: if (pair_valid) begin
                    prefix_word <= pair_yuyv;
                    state <= PREFIX;
                end
                PREFIX: if (word_ready) state <= word_last ? IDLE : BODY;
                BODY: if (append_token && remaining_pairs == 1) state <= DRAIN;
                DRAIN: if (word_ready && word_last) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
