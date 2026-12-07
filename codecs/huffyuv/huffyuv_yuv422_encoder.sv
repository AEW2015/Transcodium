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
    typedef enum logic [2:0] {IDLE, SEED, PREFIX, BODY, DRAIN} state_t;
    state_t state;
    logic [31:0] remaining_pairs, prefix_word;
    logic [7:0] past_y, past_u, past_v;
    logic [7:0] y_even, u, y_odd, v;
    logic [7:0] delta_y_even, delta_u, delta_y_odd, delta_v;
    logic [39:0] token;
    logic [6:0] token_length;
    logic [31:0] packed_word;
    logic packed_valid, packed_last, packer_ready;

    assign {v, y_odd, u, y_even} = pair_yuyv;
    assign delta_y_even = y_even - past_y;
    assign delta_u = u - past_u;
    assign delta_y_odd = y_odd - y_even;
    assign delta_v = v - past_v;

    delta_huffman4 #(.SHORT_DELTAS(SHORT_DELTAS)) table_encoder (
        .deltas({delta_v, delta_y_odd, delta_u, delta_y_even}), .symbols(3'd4), .token, .token_length
    );
    msb_word_packer packer (
        .clk, .rst, .in_valid(state == BODY && pair_valid), .in_ready(packer_ready),
        .in_bits(token), .in_count(token_length), .in_last(remaining_pairs == 1),
        .out_valid(packed_valid), .out_ready(word_ready && state != PREFIX),
        .out_word(packed_word), .out_last(packed_last)
    );

    assign frame_ready = !rst && state == IDLE && pairs_per_frame != 0;
    assign word_valid = !rst && (state == PREFIX || packed_valid);
    assign word_last = word_valid && (state == PREFIX ? remaining_pairs == 0 : packed_last);
    assign word_data = state == PREFIX ? prefix_word : packed_word;
    assign pair_ready = !rst && (state == SEED || (state == BODY && packer_ready));

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
        end else begin
            if (pair_valid && pair_ready) begin
                past_y <= y_odd;
                past_u <= u;
                past_v <= v;
                remaining_pairs <= remaining_pairs - 1'b1;
            end
            case (state)
                IDLE: if (frame_valid && frame_ready) begin
                    remaining_pairs <= pairs_per_frame;
                    state <= SEED;
                end
                SEED: if (pair_valid) begin
                    prefix_word <= pair_yuyv;
                    state <= PREFIX;
                end
                PREFIX: if (word_ready) state <= word_last ? IDLE : BODY;
                BODY: if (pair_valid && pair_ready && remaining_pairs == 1) state <= DRAIN;
                DRAIN: if (word_ready && word_last) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
