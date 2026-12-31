// Decode a compressed UHD ProRes frame into addressed 1080p NV12 columns.
module p4v2_prores_frame_half_nv12 #(
    parameter int WORKERS = 4,
    localparam int OWNER_BITS = $clog2(WORKERS)
) (
    input logic clk, rst,
    input logic [WORKERS-1:0] codec_worker_rst,
    input logic start_valid,
    output logic start_ready,
    input logic [23:0] frame_bytes,
    output logic mem_req_valid,
    input logic mem_req_ready,
    output logic [23:0] mem_req_offset,
    output logic [3:0] mem_req_bytes,
    output logic [7:0] mem_req_span,
    output logic [OWNER_BITS-1:0] mem_req_worker,
    input logic mem_rsp_valid,
    input logic [OWNER_BITS-1:0] mem_rsp_worker,
    output logic mem_rsp_ready,
    input logic [63:0] mem_rsp_data,
    input logic mem_rsp_error,
    output logic write_valid,
    input logic write_ready,
    output logic [23:0] write_offset,
    output logic [3:0] write_count,
    output logic [31:0] write_data,
    output logic [2:0] write_row,
    output logic line_valid, input logic line_ready, output logic [16:0] line_addr,
    output logic [255:0] line_data, output logic line_done,line_fault, input logic line_abort,
    output logic done_valid,
    input logic done_ready,
    output logic [4:0] done_status
);
    p4v2_prores_frame_decode #(.OVERLAP(1'b1),.WORKERS(WORKERS)) decode (
        .clk,.rst,.codec_worker_rst,.start_valid,.start_ready,.frame_bytes,
        .mem_req_valid,.mem_req_ready,.mem_req_offset,.mem_req_bytes,.mem_req_span,.mem_req_worker,
        .mem_rsp_valid,.mem_rsp_worker,.mem_rsp_ready,.mem_rsp_data,.mem_rsp_error,
        .pixel_valid(),.pixel_ready(1'b0),.pixel_plane(),.pixel_x(),.pixel_y(),.pixels(),
        .write_valid,.write_ready,.write_offset,.write_count,.write_data,.write_row,
        .line_valid,.line_ready,.line_addr,.line_data,.line_done,.line_fault,.line_abort,
        .done_valid,.done_ready,.done_status
    );
endmodule
