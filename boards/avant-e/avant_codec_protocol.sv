// SPDX-License-Identifier: 0BSD
module avant_codec_protocol #(
    parameter bit WITH_CODEC = 1, EXTERNAL_CODEC = 0,
    parameter bit PROFILE = EXTERNAL_CODEC, BURST_CONTROL = EXTERNAL_CODEC, PRORES_CODEC = 0,
    parameter int MAX_INPUT_BYTES = 65535, RESPONSE_WORDS = 2048, TIMEOUT_BITS = 24
) (
    input logic clk, rst,
    input logic rx_valid,
    output logic rx_ready,
    input logic [31:0] rx_data,
    input logic [3:0] rx_be,
    output logic tx_valid,
    input logic tx_ready,
    output logic [31:0] tx_data,
    output logic tx_last,
    input logic memory_ready,
    input logic [31:0] memory_status,
    output wire ext_flush, ext_input_valid, ext_input_last,
    output wire [7:0] ext_input_byte,
    input logic ext_input_ready,
    input logic ext_output_valid,
    input logic [7:0] ext_output_byte,
    output wire ext_output_ready,
    input logic ext_done_valid,
    input logic [7:0] ext_status,
    input logic [159:0] ext_perf,
    output logic four_beats,
    output wire ext_done_ready
);
    localparam logic [31:0] ECHO = 32'h4f484345; // "ECHO"
    localparam logic [31:0] STANDALONE = PRORES_CODEC ? 32'h524f5250 : 32'h43564548; // "PROR" or "HEVC"
    localparam logic [31:0] GOP_START = 32'h30504f47; // "GOP0"
    localparam logic [31:0] GOP_NEXT = 32'h2b504f47; // "GOP+"
    localparam logic [31:0] DDR_STATUS = 32'h3f524444; // "DDR?"
    localparam logic [31:0] BURST_MODE = 32'h53525542; // "BURS"
    localparam logic [31:0] PERF_MAGIC = 32'h31465250; // "PRF1"
    localparam logic [31:0] RESULT = 32'h31564354; // "TCV1"
    localparam int PAYLOAD_BYTES = (RESPONSE_WORDS - 3) * 4;
    localparam int PROFILE_START_BYTES = (RESPONSE_WORDS - 9) * 4;
    localparam int INPUT_BITS = $clog2(MAX_INPUT_BYTES + 1);
    localparam int WORD_BITS = $clog2(RESPONSE_WORDS);
    localparam int OUTPUT_BITS = $clog2(RESPONSE_WORDS * 4);

    typedef enum logic [2:0] {COMMAND, ARGUMENT, INGEST, WAIT_CODEC, PAD, FOOTER, ECHO_REPLY} state_t;
    state_t state;
    logic [31:0] command, echo_word;
    logic [INPUT_BITS-1:0] input_left;
    logic [31:0] input_word;
    logic [2:0] word_bytes;
    logic [WORD_BITS-1:0] words_sent;
    logic [OUTPUT_BITS-1:0] output_size;
    logic [31:0] output_word;
    logic [2:0] output_fill;
    logic [7:0] result_status;
    logic [TIMEOUT_BITS-1:0] timeout_counter;
    logic discard_payload, gop_open;
    wire argument_fire = state == ARGUMENT && rx_valid && rx_ready;
    wire payload_length_valid = rx_be == 4'hf && rx_data != 0 && rx_data <= 32'(MAX_INPUT_BYTES);
    wire continuation_allowed = command != GOP_NEXT || gop_open;
    wire expired = &timeout_counter;

    wire codec_rst = rst || state == COMMAND || state == ARGUMENT || state == ECHO_REPLY;
    wire in_valid = state == INGEST && word_bytes != 0 && input_left != 0;
    wire in_ready, out_valid, done_valid, reference_used;
    wire [7:0] out_byte, codec_status;
    wire running = state == INGEST || state == WAIT_CODEC;
    wire out_ready = running && output_fill < 4;
    wire dropping = output_size == OUTPUT_BITS'(PAYLOAD_BYTES);
    wire codec_byte = out_ready && out_valid;
    wire tx_fire = tx_valid && tx_ready;

    assign ext_flush = EXTERNAL_CODEC &&
        ((argument_fire && payload_length_valid && (command == STANDALONE || (!PRORES_CODEC && command == GOP_START))) ||
         (running && expired));
    assign ext_input_valid = EXTERNAL_CODEC && in_valid && !discard_payload;
    assign ext_input_last = input_left == 1;
    assign ext_input_byte = input_word[7:0];
    assign ext_output_ready = EXTERNAL_CODEC && out_ready && !discard_payload;
    assign ext_done_ready = EXTERNAL_CODEC && state == WAIT_CODEC && output_fill != 4 && done_valid;

    if (EXTERNAL_CODEC) begin : external_codec
        assign in_ready = ext_input_ready;
        assign out_valid = ext_output_valid && !discard_payload;
        assign out_byte = ext_output_byte;
        assign done_valid = ext_done_valid;
        assign codec_status = ext_status;
        assign reference_used = 1'b0;
    end else if (WITH_CODEC) begin : codec
        // A request starts from a fresh codec state. An inter-picture reference
        // access marks the response as rejected because this loadout stores no surface.
        uhd_transcode #(.PLANAR_BYTES(8), .SPATIAL_CTU(1)) core (
            .clk(clk), .rst(codec_rst), .s_valid(in_valid), .s_last(input_left == 1),
            .s_data(input_word[7:0]), .s_ready(in_ready),
            .byte_valid(out_valid), .byte_last(), .byte_ready(out_ready), .byte_data(out_byte),
            .done_valid(done_valid), .done_ready(1'b0), .status(codec_status),
            .recon_sb(9'd0), .recon_y(), .recon_u(), .recon_v(),
            .decoded_fire(), .scaled_fire(), .decoded_addr(), .decoded_pixels(), .scaled_pixel(),
            .external_ref_sample(64'b0), .external_ref_valid(1'b1), .external_write_ready(1'b1),
            .external_ref_ready(reference_used), .external_write_valid(), .external_ref_addr()
        );
    end else begin : loopback
        assign in_ready = 1'b1;
        assign out_valid = 1'b0;
        assign out_byte = 0;
        assign done_valid = state == WAIT_CODEC;
        assign codec_status = 8'he4;
        assign reference_used = 1'b0;
    end

    always_comb begin
        rx_ready = state == COMMAND || state == ARGUMENT ||
                   (state == INGEST && word_bytes == 0);
        tx_valid = 1'b0;
        tx_data = output_word;
        // 512-byte PHY groups keep USB IN moving and bound the TX FIFO occupancy.
        tx_last = (&words_sent[6:0]) || state == ECHO_REPLY;
        case (state)
            INGEST, WAIT_CODEC: tx_valid = output_fill == 4;
            PAD: begin
                tx_valid = 1'b1;
                // Keep the full AV1 payload capacity. Only use padding that exists.
                if (PROFILE && output_size <= OUTPUT_BITS'(PROFILE_START_BYTES)) begin
                    case (words_sent)
                        WORD_BITS'(RESPONSE_WORDS - 9): tx_data = PERF_MAGIC;
                        WORD_BITS'(RESPONSE_WORDS - 8): tx_data = ext_perf[31:0];
                        WORD_BITS'(RESPONSE_WORDS - 7): tx_data = ext_perf[63:32];
                        WORD_BITS'(RESPONSE_WORDS - 6): tx_data = ext_perf[95:64];
                        WORD_BITS'(RESPONSE_WORDS - 5): tx_data = ext_perf[127:96];
                        WORD_BITS'(RESPONSE_WORDS - 4): tx_data = ext_perf[159:128];
                        default: ;
                    endcase
                end
            end
            FOOTER: begin
                tx_valid = 1'b1;
                case (words_sent)
                    WORD_BITS'(RESPONSE_WORDS - 3): tx_data = RESULT;
                    WORD_BITS'(RESPONSE_WORDS - 2): tx_data = {24'b0, result_status};
                    default: tx_data = 32'(output_size);
                endcase
            end
            ECHO_REPLY: begin
                tx_valid = 1'b1;
                tx_data = echo_word;
            end
            default: ;
        endcase
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= COMMAND;
            command <= 0;
            echo_word <= 0;
            input_left <= 0;
            input_word <= 0;
            word_bytes <= 0;
            words_sent <= 0;
            output_size <= 0;
            output_word <= 0;
            output_fill <= 0;
            result_status <= 0;
            timeout_counter <= 0;
            discard_payload <= 0;
            gop_open <= 0;
            four_beats <= 0;
        end else begin
            if (tx_fire) begin
                words_sent <= words_sent + 1'b1;
                output_word <= 0;
                output_fill <= 0;
            end
            if (codec_byte && !dropping) begin
                output_word <= output_word | ({24'b0, out_byte} << {output_fill[1:0], 3'b000});
                output_fill <= output_fill + 1'b1;
                output_size <= output_size + 1'b1;
            end
            if (codec_byte && dropping) result_status <= 8'he3;
            if (reference_used) result_status <= 8'he2;

            case (state)
                COMMAND: if (rx_valid && rx_ready) begin
                    command <= rx_be == 4'hf ? rx_data : 0;
                    words_sent <= 0;
                    output_size <= 0;
                    result_status <= 0;
                    timeout_counter <= 0;
                    discard_payload <= 0;
                    state <= ARGUMENT;
                end
                ARGUMENT: if (rx_valid && rx_ready) begin
                    if (command == ECHO && rx_be == 4'hf) begin
                        echo_word <= rx_data;
                        state <= ECHO_REPLY;
                    end else if (BURST_CONTROL && command == BURST_MODE && rx_be == 4'hf && rx_data <= 1) begin
                        four_beats <= rx_data[0];
                        echo_word <= 32'h42555200 | rx_data;
                        state <= ECHO_REPLY;
                    end else if (EXTERNAL_CODEC && command == DDR_STATUS && rx_be == 4'hf) begin
                        echo_word <= memory_status;
                        state <= ECHO_REPLY;
                    end else if (payload_length_valid && (command == STANDALONE ||
                                 (EXTERNAL_CODEC && !PRORES_CODEC && (command == GOP_START || command == GOP_NEXT)))) begin
                        input_left <= rx_data[INPUT_BITS-1:0];
                        word_bytes <= 0;
                        state <= INGEST;
                        if (EXTERNAL_CODEC) begin
                            gop_open <= 0;
                            if (!memory_ready || !continuation_allowed) begin
                                discard_payload <= 1;
                                result_status <= !memory_ready ? 8'he5 : 8'he6;
                            end
                        end
                    end else begin
                        result_status <= 8'he0;
                        state <= PAD;
                    end
                end
                INGEST: begin
                    if (EXTERNAL_CODEC && !discard_payload) begin
                        if ((in_valid && in_ready) || (rx_valid && rx_ready)) timeout_counter <= 0;
                        else timeout_counter <= timeout_counter + 1'b1;
                        if (expired) begin
                            discard_payload <= 1;
                            result_status <= 8'he1;
                            timeout_counter <= 0;
                        end
                    end
                    if (rx_valid && rx_ready) begin
                        input_word <= rx_data;
                        word_bytes <= 4;
                        if (rx_be != 4'hf) result_status <= 8'he0;
                    end
                    if (in_valid && (in_ready || done_valid || discard_payload)) begin
                        input_left <= input_left - 1'b1;
                        input_word <= {8'b0, input_word[31:8]};
                        word_bytes <= word_bytes - 1'b1;
                        if (input_left == 1) begin
                            word_bytes <= 0;
                            timeout_counter <= 0;
                            state <= discard_payload ? PAD : WAIT_CODEC;
                        end
                    end
                end
                WAIT_CODEC: begin
                    timeout_counter <= timeout_counter + 1'b1;
                    if ((done_valid || expired) && output_fill != 4) begin
                        gop_open <= EXTERNAL_CODEC && !PRORES_CODEC && command != STANDALONE && done_valid &&
                                    codec_status == 0 && result_status == 0;
                        if (!done_valid) result_status <= 8'he1;
                        else if (codec_status != 0 && result_status == 0) result_status <= codec_status;
                        state <= words_sent == WORD_BITS'(RESPONSE_WORDS - 3) ? FOOTER : PAD;
                    end
                end
                PAD: if (tx_fire && words_sent == WORD_BITS'(RESPONSE_WORDS - 4)) state <= FOOTER;
                FOOTER: if (tx_fire && words_sent == WORD_BITS'(RESPONSE_WORDS - 1)) state <= COMMAND;
                ECHO_REPLY: if (tx_fire) state <= COMMAND;
                default: state <= COMMAND;
            endcase
        end
    end
endmodule
