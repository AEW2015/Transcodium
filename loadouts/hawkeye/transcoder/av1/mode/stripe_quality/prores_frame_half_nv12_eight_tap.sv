// Opt-in implementation of the existing native camera decoder/column boundary.
// Compile the generated deck to select this implementation.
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
    logic decoder_ready, decoder_done, decoder_pixel_ready, pixel_valid;
    logic [4:0] decoder_status;
    logic [1:0] pixel_plane, norm_plane;
    logic [11:0] pixel_x, pixel_y, norm_x, norm_y;
    logic [79:0] pixels;
    logic norm_valid, norm_ready, norm_pixel_ready, luma, luma_ready, uv_input_ready;
    logic [3:0] norm_count;
    logic [63:0] norm_data;
    logic raster_valid, raster_ready, raster_fault;
    logic [63:0] raster_pixels;
    logic scaled_valid, scaled_ready, scaled_last, scaled_started;
    logic [31:0] scaled_pixels;
    logic y_valid, y_ready, y_last, y_fault, y_finished;
    logic [23:0] y_offset, uv_offset;
    logic [2:0] y_row, uv_row;
    logic [31:0] y_data, uv_data;
    logic uv_valid, uv_ready, uv_fault, uv_pair;
    logic [3:0] uv_count;
    logic launch, picture_active, abort_path, abort_latched, abort_flushed, scaler_error, pipeline_rst;
    logic column_valid, select_y, prefer_y, captures_column, output_advance;

    assign start_ready = !rst && decoder_ready;
    assign launch = start_valid && start_ready;
    assign luma = norm_plane == 0;
    assign norm_ready = luma ? luma_ready : uv_input_ready;
    assign scaler_error = raster_fault || uv_fault || y_fault;
    // The decoder latches a nonzero status before its request/pixel drain completes.
    // Ignore the preceding picture's retained status until a new launch is accepted.
    assign abort_path = abort_latched || scaler_error || (picture_active && decoder_status != 0);
    // Throw away provisional filter data on abort, while giving the decoder a sink
    // for any remaining columns and letting the writer retire its captured word.
    assign pipeline_rst = rst || abort_path;
    assign decoder_pixel_ready = abort_path || norm_pixel_ready;
    assign output_advance = !column_valid || write_ready;
    assign select_y = y_valid && (!uv_valid || prefer_y);
    assign captures_column = !abort_path && output_advance && (y_valid || uv_valid);
    assign y_ready = !abort_path && output_advance && select_y;
    assign uv_ready = !abort_path && output_advance && !select_y;
    assign write_valid = !rst && column_valid;
    assign done_valid = !rst && decoder_done && !column_valid &&
                        ((abort_latched && abort_flushed) || (!abort_path && y_finished && !uv_valid && !uv_pair && !norm_valid));
    assign done_status = decoder_status != 0 ? decoder_status : (abort_latched ? 5'd31 : 5'd0);

    prores_frame_decode #(.OVERLAP(1'b1)) decode (
        .clk, .rst, .start_valid(launch), .start_ready(decoder_ready), .frame_bytes,
        .mem_req_valid, .mem_req_ready, .mem_req_offset, .mem_req_bytes, .mem_req_worker,
        .mem_rsp_valid, .mem_rsp_ready, .mem_rsp_data, .mem_rsp_error,
        .pixel_valid, .pixel_ready(decoder_pixel_ready), .pixel_plane, .pixel_x, .pixel_y, .pixels,
        .done_valid(decoder_done), .done_ready(done_valid && done_ready), .done_status(decoder_status)
    );

    prores_nv12 convert (
        .clk, .rst(pipeline_rst), .pixel_valid(pixel_valid && !abort_path), .pixel_ready(norm_pixel_ready),
        .pixel_plane, .pixel_x, .pixel_y, .pixels, .write_valid(norm_valid), .write_ready(norm_ready), .write_offset(),
        .write_count(norm_count), .write_data(norm_data), .write_plane(norm_plane), .write_x(norm_x), .write_y(norm_y)
    );

    prores_half_nv12_columns chroma (
        .clk, .rst(pipeline_rst), .clear_picture(launch), .in_valid(norm_valid && !luma), .in_ready(uv_input_ready),
        .in_plane(norm_plane), .in_x(norm_x), .in_y(norm_y), .in_count(norm_count), .in_data(norm_data),
        .write_valid(uv_valid), .write_ready(uv_ready), .write_offset(uv_offset), .write_count(uv_count),
        .write_data(uv_data), .write_row(uv_row), .half_waiting(uv_pair), .fault(uv_fault)
    );

    prores_luma_column_raster transpose (
        .clk, .rst(pipeline_rst), .in_valid(norm_valid && luma), .in_ready(luma_ready),
        .in_x(norm_x), .in_y(norm_y), .in_count(norm_count), .in_data(norm_data),
        .out_valid(raster_valid), .out_ready(raster_ready), .out_pixels(raster_pixels), .out_last(), .fault(raster_fault)
    );

    scale_luma_q8_raster #(.LANES(4)) scaler (
        .clk, .rst(pipeline_rst), .in_valid(raster_valid), .in_ready(raster_ready), .in_pixels(raster_pixels),
        .out_valid(scaled_valid), .out_ready(scaled_ready), .out_pixels(scaled_pixels), .out_last(scaled_last)
    );

    q8_luma_raster_columns columns (
        .clk, .rst(pipeline_rst), .in_valid(scaled_valid), .in_ready(scaled_ready), .in_pixels(scaled_pixels),
        .in_first(scaled_valid && !scaled_started), .in_last(scaled_last), .out_valid(y_valid), .out_ready(y_ready),
        .out_offset(y_offset), .out_row(y_row), .out_data(y_data), .out_last(y_last), .fault(y_fault), .slots_occupied()
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            picture_active <= 0;
            abort_latched <= 0;
            abort_flushed <= 0;
            scaled_started <= 0;
            y_finished <= 0;
            prefer_y <= 0;
            column_valid <= 0;
        end else begin
            if (launch) picture_active <= 1;
            else if (done_valid && done_ready) picture_active <= 0;
            if (launch) begin
                abort_latched <= 0;
                abort_flushed <= 0;
                scaled_started <= 0;
                y_finished <= 0;
                prefer_y <= 0;
            end else if (abort_path) begin
                abort_latched <= 1;
                abort_flushed <= 1;
            end else if (decoder_done && uv_pair && !norm_valid) begin
                abort_latched <= 1;
            end else begin
                if (scaled_valid && scaled_ready) scaled_started <= 1;
                if (y_valid && y_ready && y_last) y_finished <= 1;
                if (captures_column) prefer_y <= !select_y;
            end
            if (output_advance) begin
                column_valid <= captures_column;
                if (captures_column) begin
                    write_offset <= select_y ? y_offset : uv_offset;
                    write_count <= select_y ? 4'd4 : uv_count;
                    write_data <= select_y ? y_data : uv_data;
                    write_row <= select_y ? y_row : uv_row;
                end
            end
        end
    end
endmodule
