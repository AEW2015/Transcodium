`timescale 1ns/1ps

// Each paired host job alternates 32-byte chunks from its two pictures.
// Separate input FIFOs let both decoders run while the shared DMA feeds them.
module prores_transcode_stripe_striped #(
    parameter int DECODER_LANES = 4,
    parameter int INPUT_FIFO_DEPTH = 512,
    parameter int REFERENCE_CONTEXTS = 1
) (
    input  logic clk, reset,
    input  logic in_valid, in_last,
    input  logic [287:0] in_data,
    output logic in_ready,
    output logic byte_valid,
    input  logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last, keyframe, stream_error
);
    typedef enum logic [1:0] {JOB_START, SINGLE_PICTURE, STRIPED_PAIR} input_state_t;
    input_state_t input_state;
    logic first_stream, stripe_stream, output_stream, output_second;
    logic weighted_stripes;
    logic [17:0] first_words, second_words;
    logic signed [19:0] progress;
    logic [1:0][31:0] stripe_bytes;
    logic invalid, head, tail;
    logic [1:0] pending;
    logic [1:0] paired_jobs;
    logic [1:0] fifo_ready, core_in_valid, core_in_last, core_in_ready;
    logic [1:0][287:0] core_in_data;
    logic [1:0] core_byte_valid, core_byte_ready, core_byte_last, core_key, core_error;
    logic [1:0][7:0] core_byte_data;

    wire header = input_state == JOB_START && in_data[31:0] == 32'h72696170;
    wire [31:0] first_length = in_data[63:32];
    wire [31:0] second_length = in_data[95:64];
    wire striped = input_state == STRIPED_PAIR;
    wire selected = striped ? stripe_stream : first_stream;
    wire [31:0] remaining = stripe_bytes[selected];
    wire frame_last = striped ? remaining <= 32 : in_last;
    wire job_last = frame_last && stripe_bytes[!selected] == 0;
    wire [31:0] stripe_keep = remaining < 32 ? (32'h1 << remaining[4:0]) - 1'b1 : '1;
    wire [31:0] frame_keep = striped ? stripe_keep : in_data[287:256];
    // Follow relative progress through the two compressed pictures. Add
    // the other stream's total chunks after each 32-byte transfer.
    wire signed [19:0] progress_after = progress +
        (selected == first_stream ? $signed({2'b0, second_words}) : -$signed({2'b0, first_words}));
    wire bad_header = header && (in_last || in_data[287:256] != '1 ||
        first_length < 8 || second_length < 8 ||
        first_length > 4194304 || second_length > 4194304 || in_data[255:97] != 0);
    wire bad_chunk = striped && (in_last != job_last || in_data[287:256] != '1);
    // Four streams use alternating pairs throughout a capture.
    wire expected_pair = REFERENCE_CONTEXTS == 1 || input_state != JOB_START || header;
    wire input_bad = in_valid && (!expected_pair || bad_header || bad_chunk);
    wire input_fire = in_valid && in_ready;
    wire job_submitted = input_fire && input_state == JOB_START;
    wire picture_retired = byte_valid && byte_ready && core_byte_last[output_stream];
    wire job_retired = byte_valid && byte_ready && byte_last;

    assign in_ready = !reset && !invalid && !input_bad &&
                      (input_state != JOB_START || pending != 2) &&
                      (header || fifo_ready[selected]);
    assign byte_valid = pending != 0 && core_byte_valid[output_stream];
    assign byte_data = core_byte_data[output_stream];
    assign byte_last = core_byte_last[output_stream] && (!paired_jobs[head] || output_second);
    assign keyframe = core_key[output_stream];
    assign stream_error = invalid || (|core_error);
    assign core_byte_ready = {2{byte_ready && pending != 0}} & (2'b01 << output_stream);

    for (genvar stream = 0; stream < 2; stream++) begin : ingress
        logic full, empty, wr_busy, rd_busy;
        assign fifo_ready[stream] = !full && !wr_busy;
        assign core_in_valid[stream] = !empty && !rd_busy;
        xpm_fifo_sync #(
            .FIFO_MEMORY_TYPE("block"), .FIFO_WRITE_DEPTH(INPUT_FIFO_DEPTH),
            .WRITE_DATA_WIDTH(289), .READ_DATA_WIDTH(289), .READ_MODE("fwft"),
            .FIFO_READ_LATENCY(0), .USE_ADV_FEATURES("0000")
        ) fifo (
            .wr_clk(clk), .rst(reset), .sleep(1'b0), .injectdbiterr(1'b0), .injectsbiterr(1'b0),
            .wr_en(input_fire && !header && selected == 1'(stream)),
            .din({frame_last, frame_keep, in_data[255:0]}), .full, .wr_rst_busy(wr_busy),
            .rd_en(core_in_valid[stream] && core_in_ready[stream]),
            .dout({core_in_last[stream], core_in_data[stream]}), .empty, .rd_rst_busy(rd_busy),
            .almost_empty(), .almost_full(), .data_valid(), .dbiterr(), .overflow(),
            .prog_empty(), .prog_full(), .rd_data_count(), .sbiterr(), .underflow(), .wr_ack(), .wr_data_count()
        );
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            input_state <= JOB_START;
            invalid <= 0;
            first_stream <= 0;
            stripe_stream <= 0;
            output_stream <= 0;
            output_second <= 0;
            pending <= 0;
            head <= 0;
            tail <= 0;
        end else begin
            if (input_bad) invalid <= 1;
            if (job_submitted) begin
                paired_jobs[tail] <= header;
                tail <= !tail;
            end
            if (input_fire) begin
                if (header) begin
                    input_state <= STRIPED_PAIR;
                    stripe_stream <= first_stream;
                    stripe_bytes[first_stream] <= first_length;
                    stripe_bytes[!first_stream] <= second_length;
                    weighted_stripes <= in_data[96];
                    first_words <= 18'((first_length + 31) >> 5);
                    second_words <= 18'((second_length + 31) >> 5);
                    progress <= 0;
                end else if (striped) begin
                    stripe_bytes[selected] <= frame_last ? 0 : remaining - 32;
                    if (stripe_bytes[!selected] != 0) begin
                        progress <= progress_after;
                        stripe_stream <= weighted_stripes && !frame_last ?
                            first_stream ^ (progress_after > 0) : !selected;
                    end
                    if (job_last) input_state <= JOB_START;
                end else if (in_last) begin
                    input_state <= JOB_START;
                    first_stream <= !first_stream;
                end else input_state <= SINGLE_PICTURE;
            end
            if (picture_retired) begin
                output_stream <= !output_stream;
                output_second <= !job_retired;
            end
            if (job_retired) head <= !head;
            case ({job_submitted, job_retired})
                2'b10: pending <= pending + 1'b1;
                2'b01: pending <= pending - 1'b1;
                default: ;
            endcase
        end
    end

    prores_transcode_stripe_dual #(
        .DECODER_LANES(DECODER_LANES), .REFERENCE_CONTEXTS(REFERENCE_CONTEXTS),
        .LEVEL_41(REFERENCE_CONTEXTS == 1)
    ) dual (
        .clk, .reset({2{reset}}),
        .in_valid(core_in_valid), .in_ready(core_in_ready), .in_last(core_in_last), .in_data(core_in_data),
        .byte_valid(core_byte_valid), .byte_ready(core_byte_ready), .byte_data(core_byte_data),
        .byte_last(core_byte_last), .keyframe(core_key), .stream_error(core_error)
    );
endmodule
