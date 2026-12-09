`timescale 1ns/1ps

// Produce planar, coordinate-tagged 1920x1080 8-bit 4:2:0 from a progressive
// 3840x2160 ProRes packet. Samples are provisional through frame status.
module prores_quality_frontend #(
    parameter int DECODER_LANES = 4,
    parameter bit ALLOW_ALIGNMENT_PADDING = 1,
    parameter bit RETIME_WORD_DECODER = 0
) (
    input logic clk, reset,
    input logic in_valid, in_last,
    input logic [287:0] in_data,
    output logic in_ready,
    output logic pixel_valid,
    input logic pixel_ready,
    output logic [1:0] pixel_plane,
    output logic [10:0] pixel_x, pixel_y,
    output logic [31:0] pixel_data,
    output logic frame_valid,
    input logic frame_ready,
    output logic frame_error
);
    localparam int Y_WORDS = 1920 * 1080 / 4;
    localparam int CHROMA_WORDS = 960 * 540 / 4;
    localparam int TOTAL_WORDS = Y_WORDS + 2 * CHROMA_WORDS;

    logic first_beat_ready, first_valid, first_last, first_ready, second_valid, second_last, pair_ready;
    logic [7:0] first_data, second_data;
    logic decoded_frame, status_valid, sample_valid, sample_ready;
    logic [15:0] width, height;
    logic [3:0] status;
    logic [1:0] sample_plane;
    logic [12:0] sample_x, sample_y;
    logic [79:0] sample_data;
    logic [7:0] sample_keep;
    logic [2:0] convert_ready, converted_valid, converted_ready, scaled_valid, scaled_ready;
    logic [2:0][12:0] converted_x, converted_y;
    logic [2:0][63:0] converted_data;
    logic [2:0][10:0] scaled_x, scaled_y;
    logic [2:0][31:0] scaled_data;
    logic status_pending, malformed, geometry_ok;
    logic [19:0] outstanding;
    logic [19:0] committed_words;
    logic [1:0] selected;

    wire advance = !pixel_valid || pixel_ready;
    wire source_open = !status_pending && !status_valid;
    wire legal = sample_plane < 3 && (&sample_keep);
    wire sample_fire = sample_valid && sample_ready;
    wire produces_word = sample_fire && geometry_ok && legal &&
                         (sample_plane == 0 ? sample_y[0] : (&sample_y[1:0]));
    wire pixel_fire = pixel_valid && pixel_ready;
    wire retire = frame_valid && frame_ready;

    assign sample_ready = source_open && (!geometry_ok || !legal || convert_ready[sample_plane]);
    assign frame_valid = !reset && status_pending && outstanding == 0;
    assign frame_error = malformed || committed_words != 20'(TOTAL_WORDS);

    packet_bytes #(.TAG_WIDTH(1), .PAIR_OUTPUT(1)) reservoir (
        .clk, .reset, .beat_valid(in_valid && !status_pending), .beat_ready(first_beat_ready),
        .beat_last(in_last), .beat_data(in_data[255:0]), .beat_keep(in_data[287:256]), .beat_tag(1'b0),
        .byte_valid(first_valid), .byte_ready(first_ready), .byte_last(first_last),
        .byte_data(first_data), .byte_tag(), .second_valid, .second_last, .second_data, .pair_ready
    );
    assign in_ready = !status_pending && first_beat_ready;

    prores_packet_decode_split #(
        .LANES(DECODER_LANES), .INTERLEAVED_IDCT(1), .PARALLEL_IDCT_PASSES(1),
        .READ_CLEAR(1), .STREAM_CAPTURE(1), .WIDE_INPUT(1),
        .ALLOW_ALIGNMENT_PADDING(ALLOW_ALIGNMENT_PADDING), .RETIME_WORD_DECODER(RETIME_WORD_DECODER)
    ) decoder (
        .clk, .reset, .in_valid(first_valid), .in_last(first_last), .in_data(first_data),
        .in_ready(first_ready), .in_pair(second_valid), .in_second_last(second_last),
        .in_second(second_data), .pair_ready,
        .frame_valid(decoded_frame), .frame_ready(source_open), .width, .height, .slice_count(),
        .color_primaries(), .transfer_characteristics(), .matrix_coefficients(),
        .out_valid(sample_valid), .out_ready(sample_ready), .out_plane(sample_plane),
        .out_x(sample_x), .out_y(sample_y), .out_slice(), .out_pixel(sample_data), .out_keep(sample_keep),
        .status_valid, .status_ready(retire), .status
    );

    for (genvar plane = 0; plane < 3; plane++) begin : components
        prores_plane_to_nv12 #(.CHROMA(plane != 0), .LANES(8)) convert (
            .clk, .reset,
            .in_valid(sample_fire && legal && geometry_ok && sample_plane == 2'(plane)),
            .in_ready(convert_ready[plane]), .in_x(sample_x), .in_y(sample_y), .in_data(sample_data),
            .out_valid(converted_valid[plane]), .out_ready(converted_ready[plane]),
            .out_x(converted_x[plane]), .out_y(converted_y[plane]), .out_data(converted_data[plane])
        );
        prores_down2_plane #(.COMPONENT_WIDTH(plane == 0 ? 3840 : 1920)) scale (
            .clk, .reset, .in_valid(converted_valid[plane]), .in_ready(converted_ready[plane]),
            .in_x(converted_x[plane]), .in_y(converted_y[plane]), .in_data(converted_data[plane]),
            .out_valid(scaled_valid[plane]), .out_ready(scaled_ready[plane]),
            .out_x(scaled_x[plane]), .out_y(scaled_y[plane]), .out_data(scaled_data[plane])
        );
    end

    always_comb begin
        selected = scaled_valid[0] ? 2'd0 : scaled_valid[1] ? 2'd1 : 2'd2;
        scaled_ready = '0;
        if (advance && (|scaled_valid)) scaled_ready[selected] = 1;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            geometry_ok <= 0;
            malformed <= 0;
            status_pending <= 0;
            pixel_valid <= 0;
            outstanding <= 0;
            committed_words <= 0;
        end else begin
            if (decoded_frame && source_open)
                geometry_ok <= width == 3840 && height == 2160;
            if (sample_fire && !legal) malformed <= 1;
            if (status_valid && !status_pending) begin
                status_pending <= 1;
                if (!geometry_ok || status != 0) malformed <= 1;
            end
            if (advance) begin
                pixel_valid <= |scaled_valid;
                if (|scaled_valid) begin
                    pixel_plane <= selected;
                    pixel_x <= scaled_x[selected];
                    pixel_y <= scaled_y[selected];
                    pixel_data <= scaled_data[selected];
                end
            end
            case ({produces_word, pixel_fire})
                2'b10: outstanding <= outstanding + 1'b1;
                2'b01: outstanding <= outstanding - 1'b1;
                default: ;
            endcase
            if (pixel_fire) committed_words <= committed_words + 1'b1;
            if (retire) begin
                geometry_ok <= 0;
                malformed <= 0;
                status_pending <= 0;
                committed_words <= 0;
            end
        end
    end
endmodule
