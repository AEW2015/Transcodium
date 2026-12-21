// Same-run Sony decode, DDR write fence, UHD reread and addressed NV12 output.
module sony_au0_serial_scale_tb (
    input logic clk, rst, byte_valid, byte_last,
    input logic [7:0] byte_data,
    output logic byte_ready,
    input logic accept_coefficients, pixel_output_enable,
    output logic pps_loaded, pps_load_error, pps_weight_valid,
    output logic [7:0] observed_pps, pps_weight_value, pps_scaling_start,
    output logic [10:0] pps_scaling_end,
    output logic [2:0] pps_weight_list,
    output logic [5:0] pps_weight_index,
    output logic signed [6:0] pps_cb_offset, pps_cr_offset,
    output logic header_accepted,
    output logic [15:0] header_first_mb,
    output logic [7:0] header_pps_id,
    output logic [5:0] header_qp,
    output logic [4:0] header_cabac_start,
    output logic [2:0] ingress_error,
    output logic pixels_valid, pixels_ready,
    output logic [15:0] pixels_address,
    output logic [1:0] pixels_plane,
    output logic [3:0] pixels_x, pixels_y,
    output logic pixels_size8,
    output logic [511:0] pixels,
    output logic pixels_last, pixels_error,
    output logic codec_done_accepted, end_of_slice, codec_error,
    output logic [3:0] slice_index,
    output logic mb_terminate_valid, mb_terminate_end,
    output logic [15:0] bits_read,
    output logic [8:0] cod_range, cod_offset,
    input logic start_valid, memory_idle,
    output logic start_ready,
    input logic [31:0] current_epoch,
    input logic [32:0] surface_base,
    input logic [15:0] surface_handle,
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
    output logic busy, protocol_fault, done_valid, done_error,
    output logic [31:0] done_epoch,
    output logic [32:0] done_base,
    output logic [15:0] done_handle,
    output logic [7:0] retired_slices,

    output logic arvalid,
    input logic arready,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    input logic rvalid, rlast,
    output logic rready,
    input logic [1:0] rresp,
    input logic [6:0] rid,
    input logic [255:0] rdata,
    output logic nv12_valid, nv12_last,
    input logic nv12_ready,
    output logic [21:0] nv12_address,
    output logic [31:0] nv12_data,
    output logic [3:0] nv12_strb,
    output logic scale_start, scale_done_valid, scale_done_error,
    input logic scale_done_ready,
    output logic [15:0] scale_done_handle
);
    logic decoder_ready, reader_ready, reader_active, reader_error, scatter_error;
    logic scaled_valid, scaled_ready, scaled_last;
    logic [15:0] scaled_pixels;

    assign start_ready = decoder_ready && !reader_active;
    assign scale_start = done_valid && !done_error && reader_ready && !reader_active;
    assign scale_done_error = reader_error || scatter_error;

    always_ff @(posedge clk) begin
        if (rst) reader_active <= 0;
        else if (scale_start) reader_active <= 1;
        else if (scale_done_valid && scale_done_ready) reader_active <= 0;
    end

    sony_au0_serial_picture_tb decode (
        .clk, .rst, .byte_valid, .byte_last, .byte_data, .byte_ready, .accept_coefficients, .pixel_output_enable,
        .pps_loaded, .pps_load_error, .pps_weight_valid, .observed_pps, .pps_weight_value, .pps_scaling_start,
        .pps_scaling_end, .pps_weight_list, .pps_weight_index, .pps_cb_offset, .pps_cr_offset,
        .header_accepted, .header_first_mb, .header_pps_id, .header_qp, .header_cabac_start, .ingress_error,
        .pixels_valid, .pixels_ready, .pixels_address, .pixels_plane, .pixels_x, .pixels_y, .pixels_size8, .pixels,
        .pixels_last, .pixels_error, .codec_done_accepted, .end_of_slice, .codec_error, .slice_index,
        .mb_terminate_valid, .mb_terminate_end, .bits_read, .cod_range, .cod_offset,
        .start_valid(start_valid && !reader_active), .memory_idle, .start_ready(decoder_ready), .current_epoch,
        .surface_base, .surface_handle, .awvalid, .awready, .awaddr, .awid, .wvalid, .wready, .wdata, .wstrb,
        .bvalid, .bready, .bresp, .bid, .busy, .protocol_fault, .done_valid, .done_ready(scale_start || done_error),
        .done_error, .done_epoch, .done_base, .done_handle, .retired_slices
    );

    avc_uhd_i420_scale scaler (
        .clk, .reset(rst), .start_valid(scale_start), .start_ready(reader_ready),
        .surface_base(done_base), .surface_handle(done_handle),
        .arvalid, .arready, .araddr, .arlen, .rvalid, .rlast, .rready, .rresp, .rid, .rdata,
        .scaled_valid, .scaled_ready, .scaled_pixels, .scaled_last,
        .done_valid(scale_done_valid), .done_ready(scale_done_ready), .done_error(reader_error), .done_handle(scale_done_handle)
    );

    i420_hd_nv12_scatter scatter (
        .clk, .reset(rst), .start(scale_start), .in_valid(scaled_valid), .in_last(scaled_last),
        .in_ready(scaled_ready), .in_pixels(scaled_pixels), .out_valid(nv12_valid), .out_last(nv12_last),
        .out_ready(nv12_ready), .out_address(nv12_address), .out_data(nv12_data), .out_strb(nv12_strb), .error(scatter_error)
    );
endmodule
