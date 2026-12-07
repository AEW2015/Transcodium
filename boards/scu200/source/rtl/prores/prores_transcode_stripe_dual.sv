`timescale 1ns/1ps

// Each port keeps its own picture order, AV1 history, reset and backpressure.
module prores_transcode_stripe_dual #(
    parameter int DECODER_LANES = 4,
    parameter bit PARALLEL_IDCT_PASSES = 1,
    parameter int REFERENCE_CONTEXTS = 1,
    parameter bit LEVEL_41 = 0
) (
    input  logic clk,
    input  logic [1:0] reset,
    input  logic [1:0] in_valid, in_last,
    input  logic [1:0][287:0] in_data,
    output logic [1:0] in_ready,
    output logic [1:0] byte_valid,
    input  logic [1:0] byte_ready,
    output logic [1:0][7:0] byte_data,
    output logic [1:0] byte_last, keyframe, stream_error
);
    for (genvar stream = 0; stream < 2; stream++) begin : ports
        prores_transcode_stripe_packed #(
            .DECODER_LANES(DECODER_LANES), .PARALLEL_IDCT_PASSES(PARALLEL_IDCT_PASSES),
            .REFERENCE_CONTEXTS(REFERENCE_CONTEXTS), .LEVEL_41(LEVEL_41)
        ) codec (
            .clk, .reset(reset[stream]),
            .in_valid(in_valid[stream]), .in_last(in_last[stream]),
            .in_data(in_data[stream]), .in_ready(in_ready[stream]),
            .byte_valid(byte_valid[stream]), .byte_ready(byte_ready[stream]),
            .byte_data(byte_data[stream]), .byte_last(byte_last[stream]),
            .keyframe(keyframe[stream]), .frame_rejected(), .error(),
            .stream_error(stream_error[stream])
        );
    end
endmodule

// Diagnostic transport for two fixed alternating playlists. The existing
// queue, clock crossing and DMA observe the same frame order as a single core.
module prores_transcode_stripe_interleaved #(
    parameter int DECODER_LANES = 4,
    parameter bit PAIR_BATCHES = 0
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
    logic input_stream, output_stream;
    logic [1:0] port_in_valid, port_in_ready;
    logic [1:0] port_byte_valid, port_byte_ready, port_byte_last, port_key, port_error;
    logic [1:0][7:0] port_byte_data;
    logic input_picture_last, allow_input, allow_output, output_job_last, framing_error;
    logic [287:0] picture_data;
    wire output_picture_last = port_byte_last[output_stream];
    wire picture_submitted = in_valid && in_ready && input_picture_last;
    wire picture_retired = byte_valid && byte_ready && output_picture_last;

    assign port_in_valid = {2{in_valid && allow_input}} & (2'b01 << input_stream);
    assign in_ready = allow_input && port_in_ready[input_stream];
    assign port_byte_ready = {2{byte_ready && allow_output}} & (2'b01 << output_stream);
    assign byte_valid = allow_output && port_byte_valid[output_stream];
    assign byte_data = port_byte_data[output_stream];
    assign byte_last = output_job_last && output_picture_last;
    assign keyframe = port_key[output_stream];
    assign stream_error = framing_error || (|port_error);

    if (PAIR_BATCHES) begin : batches
        // A host job carries one frame or a pair. A non-final frame is
        // padded to a 32-byte boundary for the packed DDR and codec interfaces.
        logic first_beat, second_picture, invalid;
        logic [31:0] bytes_left;
        logic [3:0] job_ends;
        logic [1:0] head, tail;
        logic [2:0] pending;
        wire [31:0] length = {in_data[7:0], in_data[15:8], in_data[23:16], in_data[31:24]};
        wire [31:0] remaining = first_beat ? length : bytes_left;
        wire [31:0] keep = remaining < 32 ? (32'h1 << remaining[4:0]) - 1'b1 : '1;
        wire bad_header = first_beat && (length < 8 || in_data[63:32] != 32'h66706369);
        wire bad_tail = (in_last && !input_picture_last) ||
                        (second_picture && input_picture_last && !in_last);
        wire bad_beat = bad_header || bad_tail || (in_data[287:256] & keep) != keep;

        assign allow_input = !invalid && (!in_valid || !bad_beat) && pending != 4;
        assign allow_output = pending != 0;
        assign input_picture_last = remaining <= 32;
        assign picture_data = {keep, in_data[255:0]};
        assign output_job_last = job_ends[head];
        assign framing_error = invalid;

        always_ff @(posedge clk) begin
            if (reset) begin
                first_beat <= 1;
                second_picture <= 0;
                invalid <= 0;
                head <= 0;
                tail <= 0;
                pending <= 0;
            end else begin
                if (in_valid && bad_beat) invalid <= 1;
                if (in_valid && in_ready) begin
                    first_beat <= input_picture_last;
                    bytes_left <= remaining - 32;
                end
                if (picture_submitted) begin
                    job_ends[tail] <= in_last;
                    tail <= tail + 1'b1;
                    second_picture <= !in_last;
                end
                if (picture_retired) head <= head + 1'b1;
                case ({picture_submitted, picture_retired})
                    2'b10: pending <= pending + 1'b1;
                    2'b01: pending <= pending - 1'b1;
                    default: ;
                endcase
            end
        end
    end else begin : single_frames
        assign allow_input = 1;
        assign allow_output = 1;
        assign input_picture_last = in_last;
        assign picture_data = in_data;
        assign output_job_last = 1;
        assign framing_error = 0;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            input_stream <= 0;
            output_stream <= 0;
        end else begin
            if (picture_submitted) input_stream <= !input_stream;
            if (picture_retired) output_stream <= !output_stream;
        end
    end

    prores_transcode_stripe_dual #(.DECODER_LANES(DECODER_LANES)) dual (
        .clk, .reset({2{reset}}),
        .in_valid(port_in_valid), .in_ready(port_in_ready), .in_last({2{input_picture_last}}),
        .in_data({2{picture_data}}),
        .byte_valid(port_byte_valid), .byte_ready(port_byte_ready), .byte_data(port_byte_data),
        .byte_last(port_byte_last), .keyframe(port_key), .stream_error(port_error)
    );
endmodule
