// Native frame decode followed by the canonical tight UHD NV12 conversion.
// Output only describes writes. A DDR adapter must keep the destination
// provisional until successful decode and all AXI write responses.
module prores_frame_nv12 #(
    parameter bit OVERLAP = 1'b1
) (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic [23:0] frame_bytes,
    output logic mem_req_valid,
    input  logic mem_req_ready,
    output logic [23:0] mem_req_offset,
    output logic [3:0] mem_req_bytes,
    input  logic mem_rsp_valid,
    output logic mem_rsp_ready,
    input  logic [63:0] mem_rsp_data,
    input  logic mem_rsp_error,

    output logic write_valid,
    input  logic write_ready,
    output logic [23:0] write_offset,
    output logic [3:0] write_count,
    output logic [63:0] write_data,
    output logic done_valid,
    input  logic done_ready,
    output logic [4:0] done_status
);
    logic pixel_valid, pixel_ready, decode_done;
    logic [1:0] pixel_plane;
    logic [11:0] pixel_x, pixel_y;
    logic [79:0] pixels;

    assign done_valid = decode_done && !write_valid;
    prores_frame_decode #(.OVERLAP(OVERLAP)) decode (
        .clk, .rst, .start_valid, .start_ready, .frame_bytes,
        .mem_req_valid, .mem_req_ready, .mem_req_offset, .mem_req_bytes,
        .mem_rsp_valid, .mem_rsp_ready, .mem_rsp_data, .mem_rsp_error,
        .pixel_valid, .pixel_ready, .pixel_plane, .pixel_x, .pixel_y, .pixels,
        .done_valid(decode_done), .done_ready(done_ready && !write_valid), .done_status
    );
    prores_nv12 convert (
        .clk, .rst, .pixel_valid, .pixel_ready, .pixel_plane, .pixel_x, .pixel_y, .pixels,
        .write_valid, .write_ready, .write_offset, .write_count, .write_data
    );
endmodule
