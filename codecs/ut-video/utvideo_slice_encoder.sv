// Ut Video 8-bit progressive left-prediction slice payload.
// The caller supplies each plane's visible slice samples followed by the next slice descriptor.
module utvideo_slice_encoder #(
    parameter int SHORT_DELTAS = 1
) (
    input  logic        clk, rst,
    input  logic        start_valid,
    output logic        start_ready,
    input  logic [31:0] slice_samples,
    input  logic        sample_valid,
    output logic        sample_ready,
    input  logic [31:0] sample_data,
    output logic        word_valid,
    input  logic        word_ready,
    output logic [31:0] word_data,
    output logic        word_last
);
    typedef enum logic [1:0] {IDLE, INPUT_SAMPLES, DRAIN} state_t;
    state_t state;
    logic [31:0] remaining;
    logic [7:0] previous, first_delta, second_delta, third_delta, fourth_delta;
    logic [2:0] symbols;
    logic [39:0] token;
    logic [6:0] token_length;
    logic packer_ready;

    assign start_ready = !rst && state == IDLE && slice_samples != 0;
    assign sample_ready = !rst && state == INPUT_SAMPLES && packer_ready;
    assign symbols = remaining >= 4 ? 3'd4 : remaining[2:0];
    assign first_delta = sample_data[7:0] - previous;
    assign second_delta = sample_data[15:8] - sample_data[7:0];
    assign third_delta = sample_data[23:16] - sample_data[15:8];
    assign fourth_delta = sample_data[31:24] - sample_data[23:16];

    delta_huffman4 #(.SHORT_DELTAS(SHORT_DELTAS), .DESCENDING(1)) table_encoder (
        .deltas({fourth_delta, third_delta, second_delta, first_delta}), .symbols, .token, .token_length
    );
    msb_word_packer packer (
        .clk, .rst, .in_valid(state == INPUT_SAMPLES && sample_valid), .in_ready(packer_ready),
        .in_bits(token), .in_count(token_length), .in_last(remaining <= 4),
        .out_valid(word_valid), .out_ready(word_ready), .out_word(word_data), .out_last(word_last)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            remaining <= 0;
            previous <= 8'd128;
        end else begin
            case (state)
                IDLE: if (start_valid && start_ready) begin
                    remaining <= slice_samples;
                    previous <= 8'd128;
                    state <= INPUT_SAMPLES;
                end
                INPUT_SAMPLES: if (sample_valid && sample_ready) begin
                    previous <= sample_data[31:24];
                    if (remaining <= 4) begin
                        remaining <= 0;
                        state <= DRAIN;
                    end else begin
                        remaining <= remaining - 32'd4;
                    end
                end
                DRAIN: if (word_last && word_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
