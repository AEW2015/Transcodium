`timescale 1ns/1ps
// SCU200-only diagnostic. One camera transfer advances both encoders and
// the reference tap together. The two coded streams retire independently.
module stream_pair (
    input logic clk, reset, pattern,
    input logic pixel_valid,
    input logic [1:0] pixel_plane,
    input logic [10:0] pixel_x, pixel_y,
    input logic [31:0] pixel_data,
    output logic pixel_ready,
    input logic source_valid, source_good,
    output logic source_ready,
    input logic [63:0] source_frame_id, source_capture_ticks,
    output logic capture_open,
    output logic byte_valid, byte_last, byte_key,
    output logic [67:0] byte_data,
    input logic byte_ready,
    output logic error
);
    logic [63:0] frame_id, ticks;
    logic [19:0] raw_words;
    logic [31:0] first_half, elapsed;
    logic [7:0] raw_head, raw_tail;
    logic [8:0] raw_count;
    logic saved_pattern;
    (* ram_style="distributed" *) logic [63:0] raw_fifo [0:255];

    typedef enum logic [2:0] {HEADER, COPY_RAW, COPY_AV1, COPY_AV2, FOOTER} tx_t;
    tx_t state;
    logic [3:0] lane;
    logic [14:0] records;
    wire retired = byte_valid && byte_ready && byte_last;
    wire advance = !byte_valid || byte_ready;
    wire pop_raw = advance && state == COPY_RAW;
    wire pop1 = advance && state == COPY_AV1;
    wire pop2 = advance && state == COPY_AV2;
    wire ready1, ready2, src1, src2, valid1, valid2, last1, last2;
    wire abort1, abort2, key1, key2, room1, room2, eligible1, eligible2;
    wire done1, done2, saved1, saved2;
    wire [7:0] data1, data2;
    wire [63:0] word1, word2;
    wire [31:0] bytes1, bytes2, begin1, begin2, end1, end2;
    wire finished = done1 && done2;
    assign capture_open = !reset && !finished && !error;
    assign pixel_ready = ready1 && ready2 && !raw_count[8] && !done1 && !done2;
    wire accept_raw = pixel_valid && pixel_ready;
    wire put_raw = accept_raw && raw_words[0];
    // Hide the held end-of-frame indication from a core that already
    // retired this source, even if its counterpart takes many more cycles.
    assign source_ready = (done1 || src1) && (done2 || src2) && !finished;
    su65_av1_stream encoder_av1 (
        .clk, .reset, .pixel_valid(accept_raw), .pixel_ready(ready1),
        .pixel_x, .pixel_y, .pixel_plane, .pixel_data, .source_valid(source_valid && !done1),
        .source_good, .source_ready(src1), .byte_valid(valid1), .byte_data(data1),
        .byte_first(), .byte_last(last1), .byte_abort(abort1), .byte_key(key1), .byte_ready(room1)
    );
    av2_stream #(.AC(1'b1)) encoder (
        .clk, .reset, .pixel_valid(accept_raw), .pixel_ready(ready2),
        .pixel_x, .pixel_y, .pixel_plane, .pixel_data, .source_valid(source_valid && !done2),
        .source_good, .source_ready(src2), .byte_valid(valid2), .byte_data(data2),
        .byte_first(), .byte_last(last2), .byte_abort(abort2), .byte_key(key2), .byte_ready(room2)
    );
    dual_tile_fifo av1_queue (
        .clk, .reset, .retired, .elapsed, .valid(valid1), .last(last1), .data(data1),
        .key(key1), .ready(room1), .done(done1), .saved_key(saved1), .pop(pop1),
        .eligible(eligible1), .word_out(word1), .bytes(bytes1), .first_cycle(begin1), .last_cycle(end1)
    );
    dual_tile_fifo av2_queue (
        .clk, .reset, .retired, .elapsed, .valid(valid2), .last(last2), .data(data2),
        .key(key2), .ready(room2), .done(done2), .saved_key(saved2), .pop(pop2),
        .eligible(eligible2), .word_out(word2), .bytes(bytes2), .first_cycle(begin2), .last_cycle(end2)
    );
    wire [511:0] footer = {
        32'h80380350, 32'd3133440, end2, begin2, bytes2, bytes1,
        16'd64, 16'd8, 32'h38525043, end1, begin1,
        29'd0, saved2, saved_pattern, saved1, 32'd187500000, ticks, frame_id
    };
    wire eligible_raw = raw_count >= 16;
    wire have_record = eligible_raw || eligible1 || eligible2;
    // 4 MiB result slot = 30840 x (8-byte tag + 128-byte data) + 64 bytes.
    wire overflow = records == 30840;
    always_ff @(posedge clk) begin
        if (put_raw) raw_fifo[raw_tail] <= {pixel_data,first_half};
        if (reset || retired) begin
            raw_words <= 0;
            elapsed <= 0;
            raw_head <= 0;
            raw_tail <= 0;
            raw_count <= 0;
            records <= 0;
            error <= 0;
        end else begin
            if (raw_words != 0 || accept_raw) elapsed <= elapsed + 1'b1;
            if (accept_raw) begin
                raw_words <= raw_words + 1'b1;
                first_half <= pixel_data;
                if (raw_words == 0) saved_pattern <= pattern;
                else if (pattern != saved_pattern || raw_words >= 783360) error <= 1;
            end
            if ((valid1 && abort1) || (valid2 && abort2)) error <= 1;
            if (source_valid && source_ready) begin
                if (raw_words != 783360 || !source_good || pattern != saved_pattern) error <= 1;
                frame_id <= source_frame_id;
                ticks <= source_capture_ticks;
            end
            if (advance && state == HEADER && have_record) begin
                if (overflow) error <= 1;
                else records <= records + 1'b1;
            end
            if (put_raw) raw_tail <= raw_tail + 1'b1;
            if (pop_raw) raw_head <= raw_head + 1'b1;
            raw_count <= raw_count + 9'(put_raw) - 9'(pop_raw);
        end
    end

    // A record occupies 17 transfers. Service complete tile records as
    // they become available, without waiting for both cores to finish.
    always_ff @(posedge clk) begin
        if (reset || retired) begin
            state <= HEADER;
            byte_valid <= 0;
            byte_last <= 0;
            lane <= 0;
        end else if (advance) begin
            byte_valid <= !error;
            byte_last <= 0;
            byte_key <= saved1 && saved2;
            case (state)
                HEADER: begin
                    lane <= 0;
                    byte_data <= {4'd8,62'd0,eligible1 ? 2'd1 : eligible2 ? 2'd2 : 2'd0};
                    if (!have_record || overflow) begin
                        byte_valid <= 0;
                        if (!have_record && finished && !error && raw_count == 0) state <= FOOTER;
                    end else if (eligible1) state <= COPY_AV1;
                    else if (eligible2) state <= COPY_AV2;
                    else state <= COPY_RAW;
                end
                COPY_RAW, COPY_AV1, COPY_AV2: begin
                    if (state == COPY_RAW) byte_data <= {4'd8,raw_fifo[raw_head]};
                    else if (state == COPY_AV1) byte_data <= {4'd8,word1};
                    else byte_data <= {4'd8,word2};
                    lane <= lane + 1'b1;
                    if (&lane) state <= HEADER;
                end
                FOOTER: begin
                    byte_data <= {4'd8,footer[lane[2:0]*64+:64]};
                    byte_last <= &lane[2:0];
                    lane <= lane + 1'b1;
                end
                default: state <= HEADER;
            endcase
        end
    end
endmodule

// Pack accepted entropy bytes into little-endian words. A completed tile
// pads its own final word and the rest of its last record independently.
module dual_tile_fifo (
    input logic clk, reset, retired, valid, last, key, pop,
    input logic [31:0] elapsed,
    input logic [7:0] data,
    output logic ready, done, saved_key, eligible,
    output logic [63:0] word_out,
    output logic [31:0] bytes, first_cycle, last_cycle
);
    (* ram_style="distributed" *) logic [63:0] fifo [0:255];
    logic [7:0] head, tail;
    logic [8:0] count;
    logic [63:0] partial_word, next_word;
    assign ready = !done && !count[8];
    assign eligible = count >= 16 || (done && count != 0);
    assign word_out = count != 0 ? fifo[head] : 64'd0;
    wire accept = valid && ready;
    wire put = accept && (&bytes[2:0] || last);
    wire take = pop && count != 0;
    always_comb begin
        next_word = partial_word;
        next_word[bytes[2:0]*8+:8] = data;
    end
    always_ff @(posedge clk) begin
        if (put) fifo[tail] <= next_word;
        if (reset || retired) begin
            bytes <= 0;
            partial_word <= 0;
            head <= 0;
            tail <= 0;
            count <= 0;
            done <= 0;
        end else begin
            if (!done) saved_key <= key;
            if (accept) begin
                bytes <= bytes + 1'b1;
                partial_word <= put ? 0 : next_word;
                if (bytes == 0) first_cycle <= elapsed;
                if (last) begin
                    done <= 1;
                    last_cycle <= elapsed;
                end
            end
            if (put) tail <= tail + 1'b1;
            if (take) head <= head + 1'b1;
            count <= count + 9'(put) - 9'(take);
        end
    end
endmodule
