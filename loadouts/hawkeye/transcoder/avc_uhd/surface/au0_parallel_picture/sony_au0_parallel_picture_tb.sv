// Eight live, independently admitted Sony AU0 RBSPs and the existing Bank A picture fence.
module sony_au0_parallel_picture_tb (
    input logic clk, rst, memory_idle,
    input logic start_valid,
    output logic start_ready,
    input logic [31:0] current_epoch,
    input logic [32:0] surface_base,
    input logic [15:0] surface_handle,
    input logic signed [6:0] cb_offset, cr_offset,
    input logic [127:0] i16_weights, cb_weights, cr_weights,
    input logic [511:0] i8_weights,

    input logic [7:0] event_valid,
    output logic [7:0] event_ready,
    input logic [7:0][143:0] event_prefix,
    input logic [7:0][4:0] event_prefix_bytes, event_cabac_start_byte,
    input logic [7:0] event_prefix_last,
    input logic [7:0][5:0] slice_qpy,
    input logic [7:0] slice_data_valid,
    output logic [7:0] slice_data_ready,
    input logic [7:0][23:0] slice_data,
    input logic [7:0][1:0] slice_data_count,
    input logic [7:0] slice_data_last, slice_data_error,
    input logic [7:0] accept_coefficients, pixel_output_enable,

    output logic [7:0] pixels_valid, pixels_ready,
    output logic [7:0][15:0] pixels_address,
    output logic [7:0][1:0] pixels_plane,
    output logic [7:0][3:0] pixels_x, pixels_y,
    output logic [7:0] pixels_size8,
    output logic [7:0][511:0] pixels,
    output logic [7:0] pixels_last, pixels_error,
    output logic [7:0] codec_done_accepted, codec_error, end_of_slice,
    output logic [7:0] mb_terminate_valid, mb_terminate_end,
    output logic [7:0][15:0] bits_read,
    output logic [7:0][8:0] cod_range, cod_offset,

    output logic awvalid,
    input logic awready,
    output logic [32:0] awaddr,
    output logic [6:0] awid,
    output logic wvalid,
    input logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic bvalid,
    output logic bready,
    input logic [1:0] bresp,
    input logic [6:0] bid,
    output logic busy, protocol_fault, done_valid,
    input logic done_ready,
    output logic done_error,
    output logic [31:0] done_epoch,
    output logic [32:0] done_base,
    output logic [15:0] done_handle,
    output logic [7:0] retired_slices
);
    logic signed [6:0] picture_cb_offset, picture_cr_offset;
    logic [127:0] picture_i16_weights, picture_cb_weights, picture_cr_weights;
    logic [511:0] picture_i8_weights;
    logic [7:0] lane_started, lane_active, row_pixels_valid, row_done_valid;
    logic [7:0] writer_pixels_ready, writer_done_ready, writer_done_valid;
    logic [7:0][31:0] lane_epoch;
    logic [7:0][15:0] assigned_first_mb, last_pixel_mb;
    wire launched = start_valid && start_ready;

    always_ff @(posedge clk) begin
        if (launched) begin
            picture_cb_offset <= cb_offset;
            picture_cr_offset <= cr_offset;
            picture_i16_weights <= i16_weights;
            picture_i8_weights <= i8_weights;
            picture_cb_weights <= cb_weights;
            picture_cr_weights <= cr_weights;
        end
    end

    for (genvar lane = 0; lane < 8; ++lane) begin : decoders
        localparam int FIRST_ROW = lane == 0 ? 0 : 16 + 17 * (lane - 1);
        localparam logic [15:0] FIRST_MB = 16'(240 * FIRST_ROW);
        logic row_event_ready, row_data_ready;
        wire admit = busy && !lane_started[lane];
        wire starts = event_valid[lane] && event_ready[lane];
        wire send_pixels = lane_active[lane] && pixel_output_enable[lane];
        wire accepts_pixels = pixels_valid[lane] && pixels_ready[lane];
        wire done_ready_for_lane = lane_active[lane] && writer_done_ready[lane];

        assign assigned_first_mb[lane] = FIRST_MB;
        assign event_ready[lane] = admit && row_event_ready;
        assign slice_data_ready[lane] = lane_active[lane] && row_data_ready;
        assign pixels_valid[lane] = send_pixels && row_pixels_valid[lane];
        assign pixels_ready[lane] = send_pixels && writer_pixels_ready[lane];
        assign writer_done_valid[lane] = lane_active[lane] && row_done_valid[lane];
        assign codec_done_accepted[lane] = writer_done_valid[lane] && done_ready_for_lane;

        always_ff @(posedge clk) begin
            if (rst || launched) begin
                lane_started[lane] <= 0;
                lane_active[lane] <= 0;
                lane_epoch[lane] <= 0;
                last_pixel_mb[lane] <= FIRST_MB;
            end else if (starts) begin
                lane_started[lane] <= 1;
                lane_active[lane] <= 1;
                lane_epoch[lane] <= done_epoch;
            end else begin
                if (accepts_pixels && pixels_last[lane]) last_pixel_mb[lane] <= pixels_address[lane];
                if (codec_done_accepted[lane]) lane_active[lane] <= 0;
            end
        end

        sony_native_row_pixels_tb row_decoder (
            .clk, .rst, .event_valid(admit && event_valid[lane]), .event_ready(row_event_ready),
            .event_prefix(event_prefix[lane]), .event_prefix_bytes(event_prefix_bytes[lane]),
            .event_cabac_start_byte(event_cabac_start_byte[lane]), .event_prefix_last(event_prefix_last[lane]),
            .first_mb(FIRST_MB), .slice_qpy(slice_qpy[lane]),
            .slice_data_valid(lane_active[lane] && slice_data_valid[lane]), .slice_data_ready(row_data_ready),
            .slice_data(slice_data[lane]), .slice_data_count(slice_data_count[lane]), .slice_data_last(slice_data_last[lane]),
            .slice_data_error(lane_active[lane] && slice_data_error[lane]),
            .cb_offset(picture_cb_offset), .cr_offset(picture_cr_offset),
            .i16_weights(picture_i16_weights), .cb_weights(picture_cb_weights), .cr_weights(picture_cr_weights),
            .i8_weights(picture_i8_weights), .accept_coefficients(accept_coefficients[lane]),
            .pixels_valid(row_pixels_valid[lane]), .pixels_ready(pixels_ready[lane]), .pixels_address(pixels_address[lane]),
            .pixels_plane(pixels_plane[lane]), .pixels_x(pixels_x[lane]), .pixels_y(pixels_y[lane]),
            .pixels_size8(pixels_size8[lane]), .pixels(pixels[lane]), .pixels_last(pixels_last[lane]), .pixels_error(pixels_error[lane]),
            .done_valid(row_done_valid[lane]), .done_ready(done_ready_for_lane),
            .end_of_slice(end_of_slice[lane]), .done_error(codec_error[lane]),
            .mb_terminate_valid(mb_terminate_valid[lane]), .mb_terminate_end(mb_terminate_end[lane]),
            .bits_read(bits_read[lane]), .cod_range(cod_range[lane]), .cod_offset(cod_offset[lane])
        );
    end

    avc_uhd_au0_picture_surface picture (
        .clk, .reset(rst), .memory_idle, .start_valid, .start_ready, .current_epoch, .surface_base, .surface_handle,
        .decoder_epoch(lane_epoch), .pixels_valid, .pixels_ready(writer_pixels_ready),
        .pixels_address, .pixels_plane, .pixels_x, .pixels_y, .pixels_size8, .pixels, .pixels_last, .pixels_error,
        .decoder_done_valid(writer_done_valid), .decoder_done_error(codec_error), .decoder_positive_end(end_of_slice),
        .decoder_done_ready(writer_done_ready), .decoder_first_mb(assigned_first_mb), .decoder_last_mb(last_pixel_mb),
        .awvalid, .awready, .awaddr, .awid, .wvalid, .wready, .wdata, .wstrb, .bvalid, .bready, .bresp, .bid,
        .busy, .protocol_fault, .done_valid, .done_ready, .done_error, .done_epoch, .done_base, .done_handle, .retired_slices
    );
endmodule
