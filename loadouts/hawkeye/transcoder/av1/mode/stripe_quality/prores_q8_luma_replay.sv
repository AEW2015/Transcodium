// Standalone native decoder and scale comparison with a shared output service budget.
// The box control consumes all planes. The Q8 path sends chroma through the same box.
module prores_q8_luma_replay (
    input logic clk, rst, use_q8,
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
    output logic box_valid,
    input logic box_ready,
    output logic [23:0] box_offset,
    output logic [3:0] box_count,
    output logic [31:0] box_data,
    output logic scaled_valid,
    input logic scaled_ready,
    output logic [31:0] scaled_data,
    output logic scaled_first, scaled_last,
    output logic done_valid,
    input logic done_ready,
    output logic [4:0] done_status,
    output logic norm_occupied, norm_stall, held_horizontal, held_vertical, transpose_pending,
    output logic [1:0] transpose_occupied,
    output logic [2:0] horizontal_occupied, vertical_occupied,
    output logic raster_valid, raster_ready, raster_last,
    output logic [63:0] raster_pixels
);
    logic pixel_valid, pixel_ready, decoder_done;
    logic [4:0] decoder_status;
    logic [1:0] pixel_plane, norm_plane;
    logic [11:0] pixel_x, pixel_y, norm_x, norm_y;
    logic [79:0] pixels;
    logic norm_valid, norm_ready, luma_to_q8, transpose_ready, box_input_ready;
    logic [3:0] norm_count;
    logic [63:0] norm_data;
    logic box_half_waiting, box_fault, transpose_fault;
    logic scaled_started, scaled_finished;

    assign luma_to_q8 = use_q8 && norm_plane == 0;
    assign norm_ready = luma_to_q8 ? transpose_ready : box_input_ready;
    assign done_valid = decoder_done && !norm_valid && !box_valid &&
                        (!use_q8 || scaled_finished || decoder_status != 0 || transpose_fault || box_fault);
    assign done_status = decoder_status != 0 ? decoder_status :
                         (box_half_waiting || box_fault || transpose_fault ? 5'd31 : 5'd0);
    assign scaled_first = scaled_valid && !scaled_started;

    prores_frame_decode #(.OVERLAP(1'b1)) decode (
        .clk, .rst, .start_valid, .start_ready, .frame_bytes,
        .mem_req_valid, .mem_req_ready, .mem_req_offset, .mem_req_bytes, .mem_req_worker,
        .mem_rsp_valid, .mem_rsp_ready, .mem_rsp_data, .mem_rsp_error,
        .pixel_valid, .pixel_ready, .pixel_plane, .pixel_x, .pixel_y, .pixels,
        .done_valid(decoder_done), .done_ready(done_ready && done_valid), .done_status(decoder_status)
    );

    prores_nv12 convert (
        .clk, .rst, .pixel_valid, .pixel_ready, .pixel_plane, .pixel_x, .pixel_y, .pixels,
        .write_valid(norm_valid), .write_ready(norm_ready), .write_offset(), .write_count(norm_count),
        .write_data(norm_data), .write_plane(norm_plane), .write_x(norm_x), .write_y(norm_y)
    );

    prores_half_nv12_columns box_filter (
        .clk, .rst, .clear_picture(start_valid && start_ready), .in_valid(norm_valid && !luma_to_q8),
        .in_ready(box_input_ready), .in_plane(norm_plane), .in_x(norm_x), .in_y(norm_y),
        .in_count(norm_count), .in_data(norm_data), .write_valid(box_valid), .write_ready(box_ready),
        .write_offset(box_offset), .write_count(box_count), .write_data(box_data), .write_row(),
        .half_waiting(box_half_waiting), .fault(box_fault)
    );

    prores_luma_column_raster transpose (
        .clk, .rst, .in_valid(norm_valid && luma_to_q8), .in_ready(transpose_ready),
        .in_x(norm_x), .in_y(norm_y), .in_count(norm_count), .in_data(norm_data),
        .out_valid(raster_valid), .out_ready(raster_ready), .out_pixels(raster_pixels),
        .out_last(raster_last), .fault(transpose_fault)
    );

    scale_luma_q8_raster #(.LANES(4)) scaler (
        .clk, .rst, .in_valid(raster_valid), .in_ready(raster_ready), .in_pixels(raster_pixels),
        .out_valid(scaled_valid), .out_ready(scaled_ready), .out_pixels(scaled_data), .out_last(scaled_last)
    );

    always_ff @(posedge clk) begin
        if (rst || (start_valid && start_ready)) begin
            scaled_started <= 0;
            scaled_finished <= 0;
        end else if (scaled_valid && scaled_ready) begin
            scaled_started <= 1;
            if (scaled_last) scaled_finished <= 1;
        end
    end

    // Observe bounded state for the standalone replay and occupancy receipt.
    assign norm_occupied = norm_valid;
    assign norm_stall = norm_valid && !norm_ready;
    assign held_horizontal = scaler.hold_valid;
    assign held_vertical = scaler.read_slot_valid;
    assign transpose_occupied = 2'($countones(transpose.full)) +
                                2'(transpose.next_x[0] != 0 || transpose.next_x[1] != 0);
    assign transpose_pending = transpose.pending;
    assign horizontal_occupied = 3'($countones(scaler.horizontal.valid));
    assign vertical_occupied = 3'($countones(scaler.vertical.valid));
endmodule
