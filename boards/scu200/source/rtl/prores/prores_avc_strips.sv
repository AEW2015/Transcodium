`timescale 1ns/1ps

// Store two 1080p macroblock rows in AVC I_PCM order. The slice-ordered
// scaler finishes all planes in a strip before it advances to the next one.
module prores_avc_strips #(parameter bit WIDE = 0) (
    input logic clk, reset,
    input logic picture_valid,
    output logic picture_ready,
    input logic result_valid, result_supported, planes_idle,
    output logic result_ready, error,
    input logic [2:0] plane_valid,
    output logic [2:0] plane_ready,
    input logic [2:0][12:0] plane_x, plane_y,
    input logic [2:0][31:0] plane_data,
    output logic sample_word_accepted,
    output logic [31:0] sample_word,
    output logic byte_valid, byte_last,
    output logic [7:0] byte_data,
    input logic byte_ready
);
    localparam int STRIPS = 68;
    localparam int COLUMNS = 120;
    localparam int STRIP_WORDS = COLUMNS * 96;
    localparam int LAST_WORDS = STRIP_WORDS / 2;

    logic active, validated;
    logic [6:0] write_strip, read_strip;
    logic [1:0] bank_ready, bank_release;
    logic [13:0] written_words;
    logic [6:0] macroblock, word_in_mb;
    logic [13:0] read_base;
    logic issued_last, word_valid;
    wire [2:0] eligible;
    for (genvar p=0; p<3; p++) begin : current_strip
        assign eligible[p] = plane_valid[p] && 7'(plane_y[p] >> (p == 0 ? 4 : 3)) == write_strip;
    end
    wire [1:0] plane = eligible[0] ? 2'd0 : eligible[1] ? 2'd1 : 2'd2;
    wire [12:0] x = plane_x[plane], y = plane_y[plane];
    wire chroma = plane != 0;
    wire [13:0] column = 14'(chroma ? x >> 3 : x >> 4);
    wire [13:0] word_offset = chroma ?
        (plane == 1 ? 14'd64 : 14'd80) + {10'd0, y[2:0], x[2]} :
        {8'd0, y[3:0], x[3:2]};
    wire [13:0] write_address = (column << 6) + (column << 5) + word_offset;
    wire intake = active && write_strip < 7'(STRIPS) && !bank_ready[write_strip[0]];
    wire take_word = intake && |eligible;
    wire write_end = written_words == (write_strip == 7'(STRIPS-1) ? 14'(LAST_WORDS-1) : 14'(STRIP_WORDS-1));

    wire last_strip = read_strip == 7'(STRIPS-1);
    wire [6:0] bottom_address = word_in_mb < 64 ?
        (word_in_mb >= 32 ? {5'd7, word_in_mb[1:0]} : word_in_mb) :
        (word_in_mb[3] ? {word_in_mb[6:4], 3'd3, word_in_mb[0]} : word_in_mb);
    wire [13:0] read_address = read_base + 14'(last_strip ? bottom_address : word_in_mb);
    wire issue_read = active && read_strip < 7'(STRIPS) && bank_ready[read_strip[0]] &&
                      (!word_valid || (sample_word_accepted && !issued_last));
    wire last_word = word_in_mb == 95 && macroblock == 7'(COLUMNS-1);
    wire finish = byte_valid && byte_ready && byte_last;

    assign picture_ready = !reset && !active;
    // Reject a malformed result after the converter relinquishes its pending words.
    assign result_ready = active && result_valid && (!result_supported || (planes_idle && write_strip == 7'(STRIPS)));
    assign plane_ready = {3{intake && |eligible}} & (3'b001 << plane);
    assign bank_release = sample_word_accepted && issued_last ? 2'b01 << read_strip[0] : 2'b00;

    wire [1:0][31:0] memory_word;
    for (genvar bank=0; bank<2; bank++) begin : storage
        (* ram_style = "block" *) logic [31:0] data [0:STRIP_WORDS-1];
        logic [31:0] fetched;
        always_ff @(posedge clk) begin
            if (take_word && write_strip[0] == 1'(bank)) data[write_address] <= plane_data[plane];
            if (issue_read && read_strip[0] == 1'(bank)) fetched <= data[read_address];
        end
        assign memory_word[bank] = fetched;
    end
    assign sample_word = memory_word[read_strip[0]];

    always_ff @(posedge clk) begin
        if (reset || finish || (picture_valid && picture_ready)) begin
            active <= !reset && !finish;
            validated <= 0;
            error <= 0;
            write_strip <= 0;
            read_strip <= 0;
            bank_ready <= 0;
            written_words <= 0;
            macroblock <= 0;
            word_in_mb <= 0;
            read_base <= 0;
            word_valid <= 0;
            issued_last <= 0;
        end else begin
            bank_ready <= bank_ready & ~bank_release;
            if (take_word) begin
                if (write_end) begin
                    bank_ready[write_strip[0]] <= 1;
                    write_strip <= write_strip + 1'b1;
                    written_words <= 0;
                end else written_words <= written_words + 1'b1;
            end
            if (result_ready) begin
                validated <= result_supported;
                error <= !result_supported;
            end
            if (result_valid && result_supported && planes_idle && write_strip != 7'(STRIPS)) error <= 1;

            if (issue_read) begin
                word_valid <= 1;
                issued_last <= last_word;
                if (word_in_mb == 95) begin
                    word_in_mb <= 0;
                    if (last_word) begin
                        macroblock <= 0;
                        read_base <= 0;
                    end else begin
                        macroblock <= macroblock + 1'b1;
                        read_base <= read_base + 14'd96;
                    end
                end else word_in_mb <= word_in_mb + 1'b1;
            end
            if (sample_word_accepted) begin
                word_valid <= issue_read;
                if (issued_last) read_strip <= read_strip + 1'b1;
            end
        end
    end

    if (WIDE) begin : packed_words
        wire raw_valid, raw_last, packed_ready, packed_valid, packed_last;
        wire [1:0] raw_count;
        wire [15:0] raw_data;
        assign byte_valid = packed_valid && !error;
        assign byte_last = packed_last && byte_valid;

        avc_pcm_encode_wide encoder (
            .clk, .reset, .in_valid(word_valid), .in_data(sample_word),
            .in_ready(sample_word_accepted), .out_ready(packed_ready && (!raw_last || validated) && !error),
            .out_valid(raw_valid), .out_last(raw_last), .out_count(raw_count), .out_data(raw_data)
        );
        avc_run_pack_wide pack (
            .clk, .reset, .in_valid(raw_valid && (!raw_last || validated) && !error),
            .in_last(raw_last), .in_count(raw_count), .in_data(raw_data), .in_ready(packed_ready),
            .out_ready(byte_ready && !error), .out_valid(packed_valid), .out_last(packed_last), .out_data(byte_data)
        );
    end else begin : byte_stream
        logic [1:0] lane;
        wire raw_valid, raw_last, raw_ready;
        assign sample_word_accepted = word_valid && raw_ready && lane == 3;
        assign byte_valid = raw_valid && (!raw_last || validated) && !error;
        assign byte_last = raw_last && byte_valid;
        always_ff @(posedge clk) begin
            if (reset) lane <= 0;
            else if (word_valid && raw_ready) lane <= lane + 1'b1;
        end
        avc_pcm_encode encoder (
            .clk, .reset, .in_valid(word_valid), .in_data(sample_word[8*lane+:8]), .in_ready(raw_ready),
            .out_ready(byte_ready && (!raw_last || validated) && !error),
            .out_valid(raw_valid), .out_last(raw_last), .out_data(byte_data)
        );
    end
endmodule
