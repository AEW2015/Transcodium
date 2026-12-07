// SPDX-License-Identifier: 0BSD

// One bounded request is buffered before the half-duplex FT601 turns around.
// Reply payload is streamed directly. A fixed-size window ends with a count
// and status. Polling with a zero-byte request resumes a pending transfer.
module avant_stream_mailbox #(
    parameter logic [31:0] ROUTE = 32'h31435648, // HVC1
    parameter int IDLE_CYCLES = 4096,
    parameter int OUTPUT_IDLE_CYCLES = IDLE_CYCLES,
    parameter int INPUT_BYTES = 8192,
    parameter bit TRACE_BLOCK = 0,
    parameter bit PROFILE = 0,
    parameter int PROFILE_WORDS = 10,
    parameter int USB_PACKET_WORDS = 128,
    parameter int MAX_PICTURE_BYTES = 0,
    parameter bit SHORT_REPLY = 0,
    parameter bit EARLY_INPUT = 0,
    parameter bit WORD_COUNT_INPUT = 0,
    parameter bit PREFETCH_INPUT = 0,
    parameter bit BATCH_INPUT = 0,
    parameter int BATCH_STALL_CYCLES = 4194304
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
    input logic codec_online,
    output logic codec_reset,
    input logic codec_reset_done, codec_error,
    output logic s_valid, s_last,
    output logic [7:0] s_data,
    input logic s_ready,
    input logic m_valid, m_last,
    input logic [7:0] m_data,
    output logic m_ready,
    output wire [5:0] trace_index,
    input logic [31:0] trace_word,
    input logic [1:0] trace_seen,
    output wire [4:0] profile_index,
    input logic [31:0] profile_word,
    input logic profile_fault_latched
);
    localparam int INPUT_BITS = $clog2(INPUT_BYTES+1);
    localparam int INPUT_ADDR = $clog2(INPUT_BYTES/4);
    // Allow for 64 subwords per memory row when deeper EBRs map as X1.
    localparam int STAGING_GROUP_BITS = INPUT_BYTES > 32768 ? 6 : 4;
    localparam int REPLY_WORDS = 4096;
    localparam int PAYLOAD_WORDS = REPLY_WORDS - 4;
    localparam int SHORT_REPLY_WORDS = 256;
    localparam int IDLE_BITS = $clog2(OUTPUT_IDLE_CYCLES > IDLE_CYCLES ? OUTPUT_IDLE_CYCLES : IDLE_CYCLES);
    localparam int BATCH_WAIT_BITS = $clog2(BATCH_STALL_CYCLES);
    localparam int USB_PACKET_BITS = $clog2(USB_PACKET_WORDS);
    localparam int MAX_DESCRIPTOR_BYTES = WORD_COUNT_INPUT ? 262140 : 65535;
    localparam int PICTURE_BITS = $clog2(MAX_PICTURE_BYTES + MAX_DESCRIPTOR_BYTES + 1);
    typedef enum logic [3:0] {COMMAND, DESCRIPTOR, CAPTURE, RECOVER, RUN, PAD, FOOTER, TRACE, STATS} state_t;
    state_t state;
    (* ram_style = "block" *) logic [31:0] staging [0:INPUT_BYTES/4-1];
    logic [INPUT_ADDR-1:0] write_at;
    logic [INPUT_ADDR:0] captured_words, published_words;
    logic [15:0] words_left;
    logic [INPUT_BITS-1:0] input_count, input_at;
    logic input_last, keep_input, command_ok, protocol_error, frame_done;
    logic [31:0] input_word;
    logic input_loaded;
    logic [31:0] output_word;
    logic output_loaded;
    logic [13:0] output_count;
    logic [11:0] tx_at;
    logic [4:0] flags;
    logic [31:0] sequence_id;
    logic [IDLE_BITS-1:0] silent;
    logic profile_complete;
    logic [PICTURE_BITS-1:0] picture_bytes;
    logic awaiting_end;
    logic short_reply;
    logic no_reply;
    logic deferred_protocol_error, deferred_codec_error;
    logic [BATCH_WAIT_BITS-1:0] batch_wait;
    wire protocol_failed = protocol_error || deferred_protocol_error;
    wire codec_failed = codec_error || deferred_codec_error;
    wire batch_stalled = batch_wait == BATCH_WAIT_BITS'(BATCH_STALL_CYCLES - 1);
    wire [11:0] footer_at = short_reply ? 12'(SHORT_REPLY_WORDS - 4) : 12'(PAYLOAD_WORDS);
    wire [13:0] payload_limit = {footer_at, 2'b00};

    wire [15:0] length_field = rx_data[15:0];
    wire count_words = WORD_COUNT_INPUT && rx_data[21];
    wire [17:0] length = count_words ? {length_field, 2'b0} : {2'b0, length_field};
    wire [PICTURE_BITS-1:0] picture_after = picture_bytes + PICTURE_BITS'(length);
    wire picture_ok = MAX_PICTURE_BYTES == 0 || length == 0 ||
                      (!awaiting_end && picture_after <= PICTURE_BITS'(MAX_PICTURE_BYTES));
    wire [17:0] rounded_length = length + 18'd3;
    wire more_input = input_at != input_count;
    wire trace_request = TRACE_BLOCK && rx_data[18] && rx_data[17:0] == 0;
    wire profile_available = profile_complete || profile_fault_latched;
    wire profile_request = PROFILE && profile_available && rx_data[19] && rx_data[18:0] == 0;
    wire descriptor_ok = command_ok && rx_be == 4'hf && rx_data[31:23] == 0 &&
                         (!rx_data[22] || (BATCH_INPUT && length != 0 && rx_data[20:16] == 0)) &&
                         (!rx_data[21] || (WORD_COUNT_INPUT && length != 0)) &&
                         (!rx_data[20] || SHORT_REPLY) &&
                         (!rx_data[19] || profile_request) &&
                         (!rx_data[18] || trace_request) &&
                         length <= 18'(INPUT_BYTES) && (length != 0 || !rx_data[16]) &&
                         (!rx_data[17] || length == 0) && (!more_input || length == 0) && picture_ok;
    wire receive = rx_valid && rx_ready;
    wire send = tx_valid && tx_ready;
    wire input_service = state == RUN || (EARLY_INPUT && state == CAPTURE);
    wire load_input;
    wire take_input = s_valid && s_ready;
    wire retire_input_word = take_input && (input_at[1:0] == 3 || s_last);
    wire begin_input = state == DESCRIPTOR && receive && descriptor_ok && (length != 0 || rx_data[17]);
    wire take_output = m_valid && m_ready;
    wire wait_for_output = OUTPUT_IDLE_CYCLES != IDLE_CYCLES && awaiting_end && !more_input;
    wire idle_timeout = wait_for_output ? silent == IDLE_BITS'(OUTPUT_IDLE_CYCLES - 1) :
                                          silent == IDLE_BITS'(IDLE_CYCLES - 1);
    wire service_done = protocol_failed || codec_failed || frame_done ||
                        output_count == payload_limit ||
                        (EARLY_INPUT && short_reply && !input_last && !more_input) || idle_timeout;

    assign rx_ready = !rst && (state == COMMAND || state == DESCRIPTOR || state == CAPTURE);
    assign codec_reset = !rst && state == RECOVER;
    assign s_valid = !rst && codec_online && !protocol_failed && !codec_failed &&
                     input_service && more_input && input_loaded;
    assign s_last = s_valid && input_last && input_at + 1'b1 == input_count;
    assign s_data = input_word[8*input_at[1:0]+:8];
    assign m_ready = !rst && codec_online && !protocol_failed && !codec_failed &&
                     state == RUN && !no_reply && !frame_done && !output_loaded && output_count < payload_limit;
    assign trace_index = tx_at[5:0] - 1'b1;
    assign profile_index = tx_at[4:0];
    assign tx_valid = !rst && ((state == RUN && output_loaded) || state == PAD ||
                              state == FOOTER || state == TRACE || state == STATS);
    assign tx_last = tx_valid && (&tx_at[USB_PACKET_BITS-1:0]);
    always_comb begin
        tx_data = output_word;
        if (TRACE_BLOCK && state == TRACE) tx_data = tx_at == 0 ? {30'd0, trace_seen} : trace_word;
        if (PROFILE && state == STATS) tx_data = profile_word;
        if (state == FOOTER) begin
            case (tx_at[1:0])
                0: tx_data = ROUTE;
                1: tx_data = {27'd0, flags};
                2: tx_data = {18'd0, output_count};
                default: tx_data = sequence_id;
            endcase
        end
    end

    if (PREFETCH_INPUT) begin : prefetch
        logic [INPUT_ADDR:0] fetch_at, fetch_limit;
        logic [31:0] fetched_word;
        logic fetched_valid;
        // Keep the reader behind the writer's current RAM group while a
        // request arrives. Release the final partial group after capture.
        wire published = (fetch_at >> STAGING_GROUP_BITS) < (published_words >> STAGING_GROUP_BITS) ||
                         (state == RUN && fetch_at < published_words);
        wire fetch_input = input_service && !protocol_failed && !codec_failed &&
                           !fetched_valid && fetch_at < fetch_limit && published;
        assign load_input = input_service && fetched_valid && more_input &&
                            (!input_loaded || retire_input_word);
        // The BRAM enable does not depend on the decoder's ready path. A
        // word takes four byte transfers to retire, so one cycle to refill
        // the prefetch register after moving it to the serializer suffices.
        always_ff @(posedge clk) begin
            if (state == CAPTURE && receive && keep_input) staging[write_at] <= rx_data;
            if (fetch_input) fetched_word <= staging[fetch_at[INPUT_ADDR-1:0]];
            if (load_input) input_word <= fetched_word;
        end
        always_ff @(posedge clk) begin
            if (rst || begin_input || codec_failed) begin
                fetched_valid <= 0;
                fetch_at <= 0;
                fetch_limit <= begin_input ? (INPUT_ADDR+1)'(rounded_length >> 2) : '0;
            end else if (fetch_input) begin
                fetched_valid <= 1;
                fetch_at <= fetch_at + 1'b1;
            end else if (load_input) begin
                fetched_valid <= 0;
            end
        end
    end else begin : staged_input
        wire [INPUT_ADDR:0] input_word_index = (INPUT_ADDR+1)'(input_at >> 2);
        wire published = !EARLY_INPUT ||
                         (input_word_index >> STAGING_GROUP_BITS) < (published_words >> STAGING_GROUP_BITS) ||
                         (state == RUN && input_word_index < published_words);
        assign load_input = input_service && more_input && !input_loaded && published;
        always_ff @(posedge clk) begin
            if (state == CAPTURE && receive && keep_input) staging[write_at] <= rx_data;
            if (load_input) input_word <= staging[input_at[INPUT_ADDR+1:2]];
        end
    end

    always_ff @(posedge clk) begin
        if (rst || begin_input) begin
            captured_words <= 0;
            published_words <= 0;
        end else begin
            if (state == CAPTURE && receive && keep_input)
                captured_words <= captured_words + 1'b1;
            published_words <= captured_words;
        end
    end

    always_ff @(posedge clk) begin
        if (rst || !no_reply || state != RUN || take_input || load_input)
            batch_wait <= 0;
        else if (!batch_stalled)
            batch_wait <= batch_wait + 1'b1;
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= COMMAND;
            input_at <= 0;
            input_count <= 0;
            input_loaded <= 0;
            output_word <= 0;
            output_loaded <= 0;
            output_count <= 0;
            tx_at <= 0;
            sequence_id <= 0;
            profile_complete <= 0;
            picture_bytes <= 0;
            awaiting_end <= 0;
            short_reply <= 0;
            no_reply <= 0;
            deferred_protocol_error <= 0;
            deferred_codec_error <= 0;
        end else begin
            if (no_reply && state == CAPTURE && codec_error) deferred_codec_error <= 1;
            if (send) tx_at <= tx_at + 1'b1;
            if (take_input) begin
                input_at <= input_at + 1'b1;
                if (retire_input_word) input_loaded <= 0;
            end
            if (load_input) input_loaded <= 1;
            case (state)
                COMMAND: if (receive) begin
                    command_ok <= rx_data == 32'h31524658 && rx_be == 4'hf; // XFR1
                    output_count <= 0;
                    output_word <= 0;
                    output_loaded <= 0;
                    frame_done <= 0;
                    tx_at <= 0;
                    silent <= 0;
                    state <= DESCRIPTOR;
                end
                DESCRIPTOR: if (receive) begin
                    protocol_error <= !descriptor_ok;
                    short_reply <= SHORT_REPLY && rx_data[20];
                    no_reply <= BATCH_INPUT && rx_data[22];
                    keep_input <= descriptor_ok && length != 0 &&
                                  (!BATCH_INPUT || (!deferred_protocol_error && !deferred_codec_error && !codec_error));
                    if (descriptor_ok && (length != 0 || rx_data[17])) begin
                        input_at <= 0;
                        input_count <= INPUT_BITS'(length);
                        input_loaded <= 0;
                        input_last <= rx_data[16];
                        if (PROFILE) profile_complete <= 0;
                        if (MAX_PICTURE_BYTES != 0) begin
                            picture_bytes <= rx_data[17] ? '0 : picture_after;
                            awaiting_end <= rx_data[16];
                        end
                    end
                    if (length != 0) begin
                        write_at <= 0;
                        words_left <= rounded_length[17:2];
                        state <= CAPTURE;
                    end else if (descriptor_ok && trace_request) begin
                        output_count <= 14'd260;
                        flags <= {1'b0, codec_online, 3'b0};
                        state <= TRACE;
                    end else if (descriptor_ok && profile_request) begin
                        output_count <= 14'(PROFILE_WORDS * 4);
                        flags <= {1'b0, codec_online, 3'b0};
                        state <= STATS;
                    end else if (descriptor_ok && rx_data[17]) begin
                        deferred_protocol_error <= 0;
                        deferred_codec_error <= 0;
                        state <= RECOVER;
                    end else begin
                        state <= RUN;
                    end
                end
                CAPTURE: if (receive) begin
                    if (rx_be != 4'hf) protocol_error <= 1;
                    write_at <= write_at + 1'b1;
                    words_left <= words_left - 1'b1;
                    if (words_left == 1) state <= RUN;
                end
                RECOVER: if (codec_reset_done) state <= RUN;
                RUN: if (no_reply) begin
                    // Drain the chunk without turning the FT601 bus around.
                    // Keep any error until the host sends an explicit reset.
                    if (!more_input || protocol_failed || codec_failed || !codec_online || batch_stalled) begin
                        deferred_protocol_error <= protocol_failed || !codec_online || batch_stalled;
                        deferred_codec_error <= codec_failed;
                        input_at <= input_count;
                        input_loaded <= 0;
                        state <= COMMAND;
                    end
                end else begin
                    if (send) begin
                        output_word <= 0;
                        output_loaded <= 0;
                    end
                    if (take_output) begin
                        output_word[8*output_count[1:0]+:8] <= m_data;
                        output_count <= output_count + 1'b1;
                        if (output_count[1:0] == 3) output_loaded <= 1;
                        if (m_last) begin
                            frame_done <= 1;
                            if (PROFILE) profile_complete <= 1;
                            if (MAX_PICTURE_BYTES != 0) begin
                                picture_bytes <= 0;
                                awaiting_end <= 0;
                            end
                        end
                    end
                    if (take_input || take_output || send || load_input) silent <= 0;
                    else if (!output_loaded) silent <= silent + 1'b1;

                    if (service_done && !take_output && !take_input) begin
                        // Retire a full staged word on the RUN handshake. PAD
                        // sends any partial word, then zeroes to the footer.
                        flags <= {protocol_failed, codec_online, codec_failed,
                                  more_input && !deferred_protocol_error && !deferred_codec_error, frame_done};
                        if (codec_failed || deferred_protocol_error) begin
                            input_at <= input_count;
                            input_loaded <= 0;
                        end
                        state <= tx_at == footer_at ||
                                 (send && tx_at == footer_at - 1'b1) ? FOOTER : PAD;
                    end
                end
                TRACE: if (send && tx_at == 64) state <= PAD;
                STATS: if (send && tx_at == 12'(PROFILE_WORDS - 1)) state <= PAD;
                PAD: if (send) begin
                    output_word <= 0;
                    if (tx_at == footer_at - 1'b1) state <= FOOTER;
                end
                FOOTER: if (send && tx_at == footer_at + 12'd3) begin
                    sequence_id <= sequence_id + 1'b1;
                    state <= COMMAND;
                end
                default: state <= COMMAND;
            endcase
        end
    end
endmodule
