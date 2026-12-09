// Observe the staged production decoder interface and exact Bank 2B writer.
module q116_eight_tap_cancel_replay (
    input logic clk, rst, allow_column,
    input logic start_valid,
    output logic start_ready,
    input logic [23:0] frame_bytes,
    output logic mem_req_valid,
    input logic mem_req_ready,
    output logic [23:0] mem_req_offset,
    output logic [3:0] mem_req_bytes,
    input logic mem_rsp_valid,
    output logic mem_rsp_ready,
    input logic [63:0] mem_rsp_data,
    input logic mem_rsp_error,
    output logic awvalid,
    input logic awready,
    output logic [32:0] awaddr,
    output logic wvalid,
    input logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic bvalid,
    output logic bready,
    output logic done_valid, surface_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic [16:0] stripes_fenced,
    output logic decoded_valid, drained, aborting,
    output logic boundary_valid, boundary_ready,
    output logic [23:0] boundary_offset,
    output logic [3:0] boundary_count,
    output logic [31:0] boundary_data,
    output logic [2:0] boundary_row
);
    logic decoder_ready, writer_ready, write_ready, decoded_ready;
    logic [4:0] decoded_status;
    assign start_ready = decoder_ready && writer_ready;
    assign boundary_ready = allow_column && write_ready;
    assign aborting = decoder.abort_path;
    assign drained = !decoder.norm_valid && !decoder.uv_valid && !decoder.uv_pair && !decoder.column_valid &&
                     !decoder.transpose.pending && decoder.transpose.full == 0 &&
                     decoder.transpose.next_x[0] == 0 && decoder.transpose.next_x[1] == 0 &&
                     !decoder.scaler.hold_valid && !decoder.scaler.read_slot_valid && !decoder.scaler.flushing &&
                     decoder.scaler.horizontal.valid == 0 && decoder.scaler.vertical.valid == 0 &&
                     !decoder.columns.pending && decoder.columns.slots_occupied == 0;

    prores_frame_half_nv12 decoder (
        .clk, .rst, .start_valid(start_valid && writer_ready), .start_ready(decoder_ready), .frame_bytes,
        .mem_req_valid, .mem_req_ready, .mem_req_offset, .mem_req_bytes, .mem_req_worker(),
        .mem_rsp_valid, .mem_rsp_ready, .mem_rsp_data, .mem_rsp_error,
        .write_valid(boundary_valid), .write_ready(boundary_ready), .write_offset(boundary_offset), .write_count(boundary_count),
        .write_data(boundary_data), .write_row(boundary_row), .done_valid(decoded_valid), .done_ready(decoded_ready),
        .done_status(decoded_status)
    );

    prores_half_nv12_bank2b writer (
        .clk, .rst, .quiesce(1'b0), .quiesced(), .start_valid(start_valid && decoder_ready), .start_ready(writer_ready),
        .surface_base(33'h1c0020000), .write_valid(boundary_valid && allow_column), .write_ready,
        .write_offset(boundary_offset), .write_count(boundary_count), .write_data(boundary_data), .write_row(boundary_row),
        .decode_done_valid(decoded_valid), .decode_done_ready(decoded_ready), .decode_status(decoded_status),
        .done_valid, .surface_valid, .done_ready, .done_status, .published_base(), .stripes_fenced,
        .awvalid, .awready, .awaddr, .wvalid, .wready, .wdata, .wstrb, .bvalid, .bready, .bresp(2'd0), .bid(7'd0)
    );
endmodule
