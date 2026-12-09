module sony_au0_live_surface_tb (
    input logic clk, rst,
    input logic byte_valid, byte_last,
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
    output logic done_valid,
    input logic done_ready,
    output logic codec_done_accepted,
    output logic end_of_slice, done_error,
    output logic mb_terminate_valid, mb_terminate_end,
    output logic [15:0] bits_read,
    output logic [8:0] cod_range, cod_offset,
    input logic [32:0] surface_base,
    input logic [15:0] surface_handle,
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
    output logic surface_done_valid,
    input logic surface_done_ready,
    output logic surface_done_error,
    output logic [32:0] surface_done_base,
    output logic [15:0] surface_done_handle,
    output logic writer_done_valid
);
    logic surface_ready, surface_pixels_ready, surface_codec_ready;
    assign pixels_ready = pixel_output_enable && surface_pixels_ready;
    assign codec_done_accepted = done_valid && done_ready && surface_codec_ready;

    sony_au0_live_pps_tb decoder (
        .clk, .rst, .byte_valid, .byte_last, .byte_data, .byte_ready, .accept_coefficients,
        .admit_slice(surface_ready),
        .pps_loaded, .pps_load_error, .pps_weight_valid, .observed_pps, .pps_weight_value, .pps_scaling_start,
        .pps_scaling_end, .pps_weight_list, .pps_weight_index, .pps_cb_offset, .pps_cr_offset,
        .header_accepted, .header_first_mb, .header_pps_id, .header_qp, .header_cabac_start, .ingress_error,
        .pixels_valid, .pixels_ready, .pixels_address, .pixels_plane, .pixels_x, .pixels_y, .pixels_size8,
        .pixels, .pixels_last, .pixels_error, .done_valid, .done_ready(done_ready && surface_codec_ready),
        .end_of_slice, .done_error, .mb_terminate_valid, .mb_terminate_end, .bits_read, .cod_range, .cod_offset
    );

    avc_uhd_au0_surface writer (
        .clk, .reset(rst), .start_valid(header_accepted), .start_ready(surface_ready), .surface_base, .surface_handle,
        .pixels_valid(pixels_valid && pixel_output_enable), .pixels_ready(surface_pixels_ready), .pixels_address, .pixels_plane,
        .pixels_x, .pixels_y, .pixels_size8, .pixels, .pixels_last, .pixels_error,
        .decoder_done_valid(done_valid && done_ready), .decoder_done_error(done_error), .decoder_positive_end(end_of_slice),
        .decoder_done_ready(surface_codec_ready), .awvalid, .awready, .awaddr, .wvalid, .wready, .wdata, .wstrb,
        .bvalid, .bready, .bresp, .bid, .done_valid(surface_done_valid), .done_ready(surface_done_ready),
        .done_error(surface_done_error), .done_base(surface_done_base), .done_handle(surface_done_handle), .writer_done_valid
    );
endmodule
