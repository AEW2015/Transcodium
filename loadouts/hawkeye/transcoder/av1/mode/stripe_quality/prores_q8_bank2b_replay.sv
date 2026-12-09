// Standalone exercise of the existing Bank 2B writer behind the Q8 scaler.
module prores_q8_bank2b_replay (
    input logic clk, rst,
    input logic start_valid,
    output logic start_ready,
    input logic [23:0] frame_bytes,
    input logic [32:0] surface_base,
    output logic mem_req_valid,
    input logic mem_req_ready,
    output logic [23:0] mem_req_offset,
    output logic [3:0] mem_req_bytes,
    output logic [1:0] mem_req_worker,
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
    input logic [1:0] bresp,
    input logic [6:0] bid,
    output logic done_valid, surface_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic [32:0] published_base,
    output logic [16:0] stripes_fenced,
    output logic y_fire, y_last, y_raster_stall,
    output logic [2:0] y_row,
    output logic [23:0] y_offset,
    output logic [1:0] adapter_slots, writer_ingress,
    output logic [2:0] writer_lines,
    output logic [3:0] writer_b_credits
);
    logic source_ready, writer_ready, scale_valid, scale_ready, scale_first, scale_last;
    logic [31:0] scale_data, y_data, uv_data;
    logic y_valid, y_ready, y_done, y_fault, uv_valid, uv_ready;
    logic [3:0] uv_count;
    logic [23:0] uv_offset;
    logic source_done, writer_done_ready, writer_done_valid;
    logic [4:0] source_status;
    logic selected_valid, selected_ready, selected_y, prefer_y, selection_held, held_y;
    logic writer_finish;

    assign start_ready = source_ready && writer_ready;
    assign selected_y = selection_held ? held_y : (y_valid && (!uv_valid || prefer_y));
    assign selected_valid = selected_y ? y_valid : uv_valid;
    assign y_ready = selected_y && selected_ready;
    assign uv_ready = !selected_y && selected_ready;
    assign y_fire = y_valid && y_ready;
    assign y_raster_stall = scale_valid && !scale_ready;
    assign writer_done_valid = (source_done && (y_done || source_status != 0) && !selected_valid) || y_fault;
    assign writer_finish = writer_done_valid && writer_done_ready;
    assign writer_ingress = 2'(writer.stage_valid) + 2'(writer.held_valid);
    assign writer_lines = 3'($countones(writer.completed_valid));
    assign writer_b_credits = writer.pending_b;

    prores_q8_luma_replay source (
        .clk, .rst, .use_q8(1'b1), .start_valid(start_valid && writer_ready), .start_ready(source_ready), .frame_bytes,
        .mem_req_valid, .mem_req_ready, .mem_req_offset, .mem_req_bytes, .mem_req_worker,
        .mem_rsp_valid, .mem_rsp_ready, .mem_rsp_data, .mem_rsp_error,
        .box_valid(uv_valid), .box_ready(uv_ready), .box_offset(uv_offset), .box_count(uv_count), .box_data(uv_data),
        .scaled_valid(scale_valid), .scaled_ready(scale_ready), .scaled_data(scale_data),
        .scaled_first(scale_first), .scaled_last(scale_last),
        .done_valid(source_done), .done_ready(writer_finish), .done_status(source_status),
        .norm_occupied(), .norm_stall(), .held_horizontal(), .held_vertical(), .transpose_pending(),
        .transpose_occupied(), .horizontal_occupied(), .vertical_occupied(),
        .raster_valid(), .raster_ready(), .raster_last(), .raster_pixels()
    );

    q8_luma_raster_columns output_transpose (
        .clk, .rst, .in_valid(scale_valid), .in_ready(scale_ready), .in_pixels(scale_data),
        .in_first(scale_first), .in_last(scale_last), .out_valid(y_valid), .out_ready(y_ready),
        .out_offset(y_offset), .out_row(y_row), .out_data(y_data), .out_last(y_last), .fault(y_fault),
        .slots_occupied(adapter_slots)
    );

    prores_half_nv12_bank2b writer (
        .clk, .rst, .quiesce(1'b0), .quiesced(), .start_valid(start_valid && source_ready), .start_ready(writer_ready),
        .surface_base, .write_valid(selected_valid), .write_ready(selected_ready), .write_offset(selected_y ? y_offset : uv_offset),
        .write_count(selected_y ? 4'd4 : uv_count), .write_data(selected_y ? y_data : uv_data),
        .write_row(selected_y ? y_row : source.box_filter.write_row),
        .decode_done_valid(writer_done_valid), .decode_done_ready(writer_done_ready),
        .decode_status(y_fault ? 5'd31 : source_status), .done_valid, .surface_valid, .done_ready, .done_status,
        .published_base, .stripes_fenced, .awvalid, .awready, .awaddr, .wvalid, .wready, .wdata, .wstrb, .bvalid, .bready, .bresp, .bid
    );

    always_ff @(posedge clk) begin
        if (rst || (start_valid && start_ready)) begin
            prefer_y <= 0;
            selection_held <= 0;
            y_done <= 0;
        end else begin
            if (selected_valid && selected_ready) begin
                prefer_y <= !selected_y;
                selection_held <= 0;
            end else if (selected_valid) begin
                selection_held <= 1;
                held_y <= selected_y;
            end
            if (y_fire && y_last) y_done <= 1;
        end
    end
endmodule
