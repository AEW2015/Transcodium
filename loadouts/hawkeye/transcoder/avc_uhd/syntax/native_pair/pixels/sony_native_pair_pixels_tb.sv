// Join the native bounded entropy package and row-local pixel reconstruction.
module sony_native_pair_pixels_tb (
    input logic clk, rst,
    input logic event_valid,
    output logic event_ready,
    input logic [143:0] event_prefix,
    input logic [4:0] event_prefix_bytes, event_cabac_start_byte,
    input logic event_prefix_last,
    input logic [15:0] first_mb,
    input logic [5:0] slice_qpy,
    input logic slice_data_valid,
    output logic slice_data_ready,
    input logic [23:0] slice_data,
    input logic [1:0] slice_data_count,
    input logic slice_data_last,
    input logic signed [6:0] cb_offset, cr_offset,
    input logic [127:0] i16_weights, cb_weights, cr_weights,
    input logic [511:0] i8_weights,
    input logic accept_coefficients,
    output logic pixels_valid,
    input logic pixels_ready,
    output logic [15:0] pixels_address,
    output logic [1:0] pixels_plane,
    output logic [3:0] pixels_x, pixels_y,
    output logic pixels_size8,
    output logic [511:0] pixels,
    output logic pixels_last, pixels_error,
    output logic done_valid,
    input logic done_ready,
    output logic end_of_slice, done_error,
    output logic mb_terminate_valid, mb_terminate_end,
    output logic [15:0] bits_read,
    output logic [8:0] cod_range, cod_offset
);
    logic header_valid, header_ready, header_transform_8x8, recon_idle;
    logic [15:0] header_address;
    logic [1:0] header_i16_mode, header_chroma_mode;
    logic [63:0] header_luma_modes;
    logic [5:0] header_qp;
    logic block_valid, block_ready, block_last, block_error;
    logic [4:0] block_index;
    logic [1023:0] block_levels;
    logic entropy_done, entropy_error;

    assign done_valid = entropy_done && recon_idle;
    assign done_error = entropy_error;

    avc_i_first_mb_entropy #(.MAX_MACROBLOCKS(2)) entropy (
        .clk, .rst, .event_valid, .event_ready, .event_prefix, .event_prefix_bytes, .event_cabac_start_byte,
        .event_prefix_last, .first_mb, .slice_qpy, .transform_8x8_allowed(1'b1),
        .slice_data_valid, .slice_data_ready, .slice_data, .slice_data_count, .slice_data_last, .slice_data_error(1'b0),
        .header_valid, .header_ready, .mb_address(header_address), .mb_type(), .transform_8x8(header_transform_8x8),
        .intra16_mode(header_i16_mode), .chroma_mode(header_chroma_mode), .cbp_chroma(), .luma_modes(header_luma_modes),
        .cbp_luma(), .qp_y(header_qp), .delta_present(), .qp_delta(),
        .block_valid, .block_ready(block_ready && accept_coefficients), .block_index, .block_coded(),
        .block_significant(), .block_levels, .block_last, .block_error, .done_valid(entropy_done),
        .done_ready(done_ready && recon_idle), .end_of_slice, .done_error(entropy_error),
        .mb_terminate_valid, .mb_terminate_end, .bits_read, .cod_range, .cod_offset
    );

    avc_uhd_i_pair_reconstruct reconstruction (
        .clk, .reset(rst || (entropy_done && entropy_error)), .slice_start(event_valid && event_ready),
        .header_valid, .header_ready, .header_address, .header_transform_8x8, .header_i16_mode,
        .header_chroma_mode, .header_luma_modes, .header_qp, .cb_offset, .cr_offset, .i16_weights, .cb_weights,
        .cr_weights, .i8_weights, .block_valid(block_valid && accept_coefficients), .block_ready, .block_index,
        .block_error, .block_last, .block_levels, .pixels_valid, .pixels_ready, .pixels_address, .pixels_plane,
        .pixels_x, .pixels_y, .pixels_size8, .pixels, .pixels_last, .pixels_error, .idle(recon_idle)
    );
endmodule
