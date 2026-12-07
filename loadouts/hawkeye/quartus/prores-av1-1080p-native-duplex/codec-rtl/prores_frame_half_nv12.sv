// Decode a compressed UHD ProRes frame into addressed 1080p NV12 columns.
module prores_frame_half_nv12 (
    input logic clk, rst,
    input logic start_valid,
    output logic start_ready,
    input logic [23:0] frame_bytes,
    output logic mem_req_valid,
    input logic mem_req_ready,
    output logic [23:0] mem_req_offset,
    output logic [3:0] mem_req_bytes,
    output logic [1:0] mem_req_worker,
    input logic mem_rsp_valid,
    output logic mem_rsp_ready,
    input logic [63:0] mem_rsp_data,
    input logic mem_rsp_error,
    output logic write_valid,
    input logic write_ready,
    output logic [23:0] write_offset,
    output logic [3:0] write_count,
    output logic [31:0] write_data,
    output logic [2:0] write_row,
    output logic done_valid,
    input logic done_ready,
    output logic [4:0] done_status
);
    logic pixel_valid, pixel_ready, decode_done;
    logic [4:0] decode_status;
    logic [1:0] pixel_plane, norm_plane;
    logic [11:0] pixel_x, pixel_y, norm_x, norm_y;
    logic [79:0] pixels;
    logic norm_valid, norm_ready, half_waiting, shape_fault;
    logic [3:0] norm_count;
    logic [63:0] norm_data;

    assign done_valid = decode_done && !norm_valid && !write_valid;
    assign done_status = decode_status != 0 ? decode_status : (half_waiting || shape_fault ? 5'd31 : 5'd0);

    prores_frame_decode #(.OVERLAP(1'b1)) decode (
        .clk,.rst,.start_valid,.start_ready,.frame_bytes,
        .mem_req_valid,.mem_req_ready,.mem_req_offset,.mem_req_bytes,.mem_req_worker,
        .mem_rsp_valid,.mem_rsp_ready,.mem_rsp_data,.mem_rsp_error,
        .pixel_valid,.pixel_ready,.pixel_plane,.pixel_x,.pixel_y,.pixels,
        .done_valid(decode_done),.done_ready(done_ready && done_valid),.done_status(decode_status)
    );

    prores_nv12 convert (
        .clk,.rst,.pixel_valid,.pixel_ready,.pixel_plane,.pixel_x,.pixel_y,.pixels,
        .write_valid(norm_valid),.write_ready(norm_ready),.write_offset(),
        .write_count(norm_count),.write_data(norm_data),.write_plane(norm_plane),
        .write_x(norm_x),.write_y(norm_y)
    );

    prores_half_nv12_columns scale (
        .clk,.rst,.clear_picture(start_valid && start_ready),
        .in_valid(norm_valid),.in_ready(norm_ready),.in_plane(norm_plane),
        .in_x(norm_x),.in_y(norm_y),.in_count(norm_count),.in_data(norm_data),
        .write_valid,.write_ready,.write_offset,.write_count,.write_data,.write_row,.half_waiting,.fault(shape_fault)
    );
endmodule
