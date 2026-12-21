// Complete low-overhead q120 packet from two live NV12 tiles.
module av1_camera_buffered_packet (
    input  logic clk, rst,
    input  logic frame_start_valid,
    output logic frame_start_ready,
    input  logic [6:0] order_hint,
    input  logic disable_frame_end_update_cdf,
    input  logic context_update_tile_id,
    input  logic [2:0] loop_filter_sharpness,
    input  logic loop_filter_delta_enabled,

    output logic [1:0] mem_req_valid,
    input  logic [1:0] mem_req_ready,
    output logic [21:0] mem_req_address[2],
    input  logic [1:0] mem_rsp_valid,
    output logic [1:0] mem_rsp_ready,
    input  logic [63:0] mem_rsp_data[2],

    output logic out_valid,
    input  logic out_ready,
    output logic [7:0] out_byte,
    output logic out_last,
    output logic frame_done_valid,
    input  logic frame_done_ready,
    output logic frame_error
);
    logic start, frame_startable, prefix_startable;
    logic frame_valid, frame_ready, frame_last;
    logic [7:0] frame_byte;

    assign frame_start_ready = frame_startable && prefix_startable;
    assign start = frame_start_valid && frame_start_ready;

    av1_camera_buffered_frame frame_encoder (
        .clk, .rst, .frame_start_valid(start), .frame_start_ready(frame_startable),
        .order_hint, .disable_frame_end_update_cdf, .context_update_tile_id,
        .loop_filter_sharpness, .loop_filter_delta_enabled, .mem_req_valid,
        .mem_req_ready, .mem_req_address, .mem_rsp_valid, .mem_rsp_ready, .mem_rsp_data,
        .out_valid(frame_valid), .out_ready(frame_ready), .out_byte(frame_byte), .out_last(frame_last),
        .frame_done_valid, .frame_done_ready, .frame_error
    );

    av1_camera_packet_prefix packet (
        .clk, .rst, .start_valid(start), .start_ready(prefix_startable),
        .frame_valid, .frame_ready, .frame_byte, .frame_last, .out_valid, .out_ready, .out_byte, .out_last
    );
endmodule
