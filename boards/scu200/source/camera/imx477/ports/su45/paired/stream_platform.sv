`timescale 1ns/1ps
module stream_platform (
    input wire bme, pcie_user_clk, pcie_recovery_request, pcie_requester_link_reset, resetn,
    output wire pcie_recovery_ack,
    input wire [255:0] cq_data, rc_data,
    input wire [87:0] cq_user,
    input wire [42:0] rc_user,
    input wire [7:0] cq_keep,
    input wire cq_last, cq_valid, rc_valid, cc_ready, rq_ready,
    output wire cq_ready, cc_last, cc_valid, rq_last, rq_valid,
    output wire [255:0] cc_data, rq_data,
    output wire [7:0] cc_keep, rq_keep,
    output wire [32:0] cc_user,
    output wire [61:0] rq_user,
    input wire cam_link_ref200, cam_link_request_ready, cam_link_error, cam_link_pattern,
    input wire cam_link_pixel_valid, cam_link_source_valid, cam_link_source_good,
    input wire [1:0] cam_link_pixel_plane,
    input wire [10:0] cam_link_pixel_x, cam_link_pixel_y,
    input wire [31:0] cam_link_pixel_data,
    input wire [63:0] cam_link_source_capture_ticks, cam_link_source_frame_id,
    output wire cam_link_clk, cam_link_reset, cam_link_capture_open,
    output wire cam_link_request_valid, cam_link_request_last,
    output wire cam_link_pixel_ready, cam_link_source_ready
);
    wire reset_pcie, reset_codec, online, flush, endpoint_error, pair_error;
    wire hevc_valid, hevc_last, hevc_ready;
    wire [287:0] hevc_data;
    wire av1_valid, av1_last, av1_keyframe, av1_ready;
    wire [67:0] av1_data;
    wire byte_valid, byte_ready, byte_last, byte_key;
    wire [67:0] byte_data;

    stream_clocks clocks (.ref200(cam_link_ref200), .resetn, .pcie_clk(pcie_user_clk),
        .codec_clk(cam_link_clk), .reset_codec, .reset_pcie);

    pcie_queued_codec_transport #(
        .CAPACITY_BEATS(131072), .INPUT_CAPACITY_BEATS(131072),
        .INPUT_FOURCC(32'h366d6163), .INPUT_WIDTH(288), .RESULT_WIDTH(68)
    ) user_application (
        .clk(pcie_user_clk), .reset(reset_pcie), .bme, .memory_ready(1'b1),
        .recovery_request(pcie_recovery_request), .recovery_ack(pcie_recovery_ack),
        .requester_link_reset(pcie_requester_link_reset),
        .cq_data, .cq_user, .cq_keep, .cq_valid, .cq_last, .cq_ready,
        .cc_data, .cc_user, .cc_keep, .cc_valid, .cc_last, .cc_ready,
        .rq_data, .rq_user, .rq_keep, .rq_valid, .rq_last, .rq_ready,
        .rc_data, .rc_user, .rc_valid,
        .codec_reset(flush), .codec_link_ready(online),
        .codec_error(endpoint_error), .codec_needs_independent(1'b1),
        .hevc_valid, .hevc_ready, .hevc_last, .hevc_data,
        .av1_valid, .av1_ready, .av1_last, .av1_keyframe, .av1_data,
        .codec_fence_ready(1'b0),
        .raw_desc_valid(1'b0), .raw_desc_slot(1'b0), .raw_desc_base('0),
        .raw_desc_frame_id('0), .raw_release_ready(1'b0), .raw_cmd_ready(1'b0),
        .raw_data_valid(1'b0), .raw_data_last(1'b0), .raw_data('0),
        .raw_data_keep('0), .raw_data_id('0), .raw_cancel_valid(1'b0),
        .raw_status_valid(1'b0), .raw_status_id('0), .raw_status_good(1'b0),
        .arready(1'b0), .rvalid(1'b0), .rdata('0), .rresp('0), .rlast(1'b0),
        .awready(1'b0), .wready(1'b0), .bvalid(1'b0), .bresp('0)
    );
    codec_clock_bridge #(.INPUT_WIDTH(288), .RESULT_WIDTH(68), .WAIT_MEMORY_DRAIN(0))
    codec_cdc (
        .pcie_clk(pcie_user_clk), .pcie_reset(reset_pcie), .pcie_flush(flush),
        .pcie_online(online), .pcie_codec_error(endpoint_error),
        .pcie_hevc_valid(hevc_valid), .pcie_hevc_ready(hevc_ready),
        .pcie_hevc_last(hevc_last), .pcie_hevc_data(hevc_data),
        .pcie_av1_valid(av1_valid), .pcie_av1_ready(av1_ready),
        .pcie_av1_last(av1_last), .pcie_av1_keyframe(av1_keyframe), .pcie_av1_data(av1_data),
        .codec_clk(cam_link_clk), .codec_clock_reset(reset_codec), .codec_reset(cam_link_reset),
        .codec_error(pair_error || cam_link_error), .codec_memory_drained(1'b1),
        .codec_hevc_valid(cam_link_request_valid), .codec_hevc_ready(cam_link_request_ready),
        .codec_hevc_last(cam_link_request_last),
        .codec_av1_valid(byte_valid), .codec_av1_ready(byte_ready),
        .codec_av1_data(byte_data), .codec_av1_last(byte_last), .codec_av1_keyframe(byte_key),
        .pcie_fence_valid(1'b0), .pcie_fence_good(1'b0), .codec_fence_ready(1'b0)
    );
    stream_pair pair (
        .clk(cam_link_clk), .reset(cam_link_reset), .pattern(cam_link_pattern),
        .pixel_valid(cam_link_pixel_valid), .pixel_ready(cam_link_pixel_ready),
        .pixel_x(cam_link_pixel_x), .pixel_y(cam_link_pixel_y),
        .pixel_plane(cam_link_pixel_plane), .pixel_data(cam_link_pixel_data),
        .capture_open(cam_link_capture_open), .source_valid(cam_link_source_valid),
        .source_ready(cam_link_source_ready), .source_good(cam_link_source_good),
        .source_capture_ticks(cam_link_source_capture_ticks), .source_frame_id(cam_link_source_frame_id),
        .byte_valid, .byte_ready, .byte_last, .byte_key, .byte_data, .error(pair_error)
    );
endmodule
