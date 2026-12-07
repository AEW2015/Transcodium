`timescale 1ns/1ps

// Experimental UHD ProRes reconstruction to restricted HD AV1 path.
// Eight 10-bit samples arrive in decoder block order with plane coordinates.
// Keep only line pairs and the rounded box filter's encoded block sums.
module prores_stripe_av1 #(
    parameter int REFERENCE_CONTEXTS = 1,
    parameter bit LEVEL_41 = 0
) (
    input  logic clk, reset,
    input  logic sample_valid,
    output logic sample_ready,
    input  logic [1:0] sample_plane,
    input  logic [12:0] sample_x, sample_y,
    input  logic [79:0] sample_data,
    input  logic frame_valid, frame_supported,
    output logic frame_ready, frame_rejected,
    output logic byte_valid,
    input  logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last, keyframe, error
);
    localparam logic [10:0] LAST_BLOCK = 2039;
    localparam logic [20:0] Y_BEATS = 3840 * 2160 / 8;
    localparam logic [20:0] UV_BEATS = 1920 * 2160 / 8;
    typedef enum logic [2:0] {CLEAR, CAPTURE, DRAIN, SEND, SEND_LAST} phase_t;
    phase_t phase;
    logic [10:0] index, stats_address;
    logic [2:0] drain_count;
    logic bad_sample, commit_supported;
    logic [20:0] samples [3];
    logic [2:0] convert_ready, converted_valid;
    logic [2:0][12:0] converted_x, converted_y;
    logic [2:0][63:0] converted_data;
    logic [2:0][19:0] component_sum;
    logic stats_valid, stats_ready;

    wire legal_position = sample_plane < 3 && sample_y < 2160 && sample_x[2:0] == 0 &&
                          sample_x < (sample_plane == 0 ? 3840 : 1920);
    wire room = legal_position && samples[sample_plane] < (sample_plane == 0 ? Y_BEATS : UV_BEATS);
    wire take_sample = sample_valid && sample_ready;
    wire read_sums = phase == SEND && (!stats_valid || stats_ready);
    wire clear_sums = !reset && phase == CLEAR;

    assign frame_ready = !reset && phase == CAPTURE;
    assign sample_ready = frame_ready && !frame_valid &&
                          (!room || bad_sample || convert_ready[sample_plane]);

    for (genvar component = 0; component < 3; component++) begin : plane
        prores_plane_to_nv12 #(.CHROMA(component != 0), .LANES(8)) convert (
            .clk, .reset, .in_valid(take_sample && room && !bad_sample && sample_plane == 2'(component)),
            .in_ready(convert_ready[component]), .in_x(sample_x), .in_y(sample_y),
            .in_data(sample_data), .out_valid(converted_valid[component]), .out_ready(1'b1),
            .out_x(converted_x[component]), .out_y(converted_y[component]),
            .out_data(converted_data[component])
        );
        spatial_plane_sums #(
            .COMPONENT_WIDTH(component == 0 ? 3840 : 1920), .BLOCK_SHIFT(component == 0 ? 6 : 5)
        ) reduce (
            .clk, .reset, .in_valid(converted_valid[component]),
            .in_x(converted_x[component]), .in_y(converted_y[component]), .in_data(converted_data[component]),
            .clear_valid(clear_sums), .clear_address(index), .read_valid(read_sums),
            .read_address(index), .read_sum(component_sum[component])
        );
    end

    color_hd_spatial #(
        .INTER_RESIDUALS(1), .EXACT_RATE(1), .PRECOMPUTED_SUMS(1),
        .REFERENCE_CONTEXTS(REFERENCE_CONTEXTS), .LEVEL_41(LEVEL_41)
    ) encoder (
        .clk, .reset, .pixel_valid(1'b0), .pixel_ready(), .pixel_data(16'd0), .force_key(1'b0),
        .byte_valid, .byte_ready, .byte_data, .byte_last, .keyframe, .error,
        .recon_address(11'd0), .recon_block(),
        .stats_valid, .stats_ready, .stats_address,
        .stats_y(component_sum[0]), .stats_u(component_sum[1]), .stats_v(component_sum[2])
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= CLEAR;
            index <= 0;
            stats_valid <= 0;
            frame_rejected <= 0;
        end else begin
            frame_rejected <= 0;
            if (!stats_valid || stats_ready) stats_valid <= read_sums;
            if (read_sums) stats_address <= index;
            case (phase)
                CLEAR: begin
                    if (index == LAST_BLOCK) begin
                        index <= 0;
                        for (int component = 0; component < 3; component++) samples[component] <= 0;
                        bad_sample <= 0;
                        phase <= CAPTURE;
                    end else index <= index + 1'b1;
                end
                CAPTURE: begin
                    if (take_sample) begin
                        if (!room) bad_sample <= 1;
                        else samples[sample_plane] <= samples[sample_plane] + 1'b1;
                    end
                    if (frame_valid) begin
                        commit_supported <= frame_supported && !bad_sample && samples[0] == Y_BEATS &&
                                            samples[1] == UV_BEATS && samples[2] == UV_BEATS;
                        // With converter outputs always ready, two conversion
                        // and three reduction stages have drained by count 4.
                        drain_count <= 4;
                        phase <= DRAIN;
                    end
                end
                DRAIN: begin
                    if (drain_count != 0) drain_count <= drain_count - 1'b1;
                    else if (commit_supported) phase <= SEND;
                    else begin
                        frame_rejected <= 1;
                        phase <= CLEAR;
                    end
                end
                SEND: if (read_sums) begin
                    if (index == LAST_BLOCK) begin
                        index <= 0;
                        phase <= SEND_LAST;
                    end else index <= index + 1'b1;
                end
                SEND_LAST: if (stats_ready) phase <= CLEAR;
                default: phase <= CLEAR;
            endcase
        end
    end
endmodule
