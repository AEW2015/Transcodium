// Native continuous CABAC and reconstructed sample handoff at the first row boundary.
module sony_native_row_pixels_tb (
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
    logic neighbor_valid, neighbor_ready, neighbor_top_available, saved_pixel_top_available;
    logic [34:0] neighbor_top_metadata, bottom_metadata;
    logic [255:0] neighbor_top_pixels, saved_pixel_top, bottom_pixels;
    logic pending, retire_ready;
    logic [3:0] chroma_block;
    logic [3:0] pixel_count;
    logic [4:0] header_mb_type;
    logic [3:0] header_cbp_luma;
    logic [1:0] header_cbp_chroma;
    logic block_coded;

    assign pixel_count = pixels_size8 ? 4'd8 : 4'd4;
    assign chroma_block = 4'(block_index - (header_transform_8x8 ? 5'd4 : 5'd17));

    avc_i_row_neighbors previous_row (
        .clk, .reset(rst || (entropy_done && entropy_error)),
        .slice_start_valid(event_valid && event_ready), .slice_start_ready(),
        .request_valid(neighbor_ready), .request_ready(), .column(),
        .response_valid(neighbor_valid), .response_ready(neighbor_ready),
        .top_available(neighbor_top_available), .top_right_available(), .top_left_available(),
        .top_metadata(neighbor_top_metadata), .top_right_metadata(), .top_pixels(neighbor_top_pixels),
        .top_right_pixels(), .top_left_pixels(),
        .retire_valid(pending), .retire_ready, .retire_metadata(bottom_metadata), .retire_bottom_pixels(bottom_pixels)
    );

    always_ff @(posedge clk) begin
        if (rst || (event_valid && event_ready)) begin
            pending <= 0;
        end else begin
            if (neighbor_valid && neighbor_ready) begin
                saved_pixel_top <= neighbor_top_pixels;
                saved_pixel_top_available <= neighbor_top_available;
            end
            if (header_valid && header_ready) begin
                bottom_metadata <= {11'd0, header_cbp_chroma, header_cbp_luma[3:2],
                                    (header_chroma_mode != 0), 1'b0, header_transform_8x8,
                                    (header_mb_type != 0), (header_transform_8x8 ? header_luma_modes[63:48] : 16'h2222)};
            end
            if (block_valid && block_ready && accept_coefficients) begin
                if (header_transform_8x8) begin
                    if (block_index == 2) bottom_metadata[26:25] <= {2{block_coded}};
                    if (block_index == 3) bottom_metadata[28:27] <= {2{block_coded}};
                end else begin
                    case (block_index)
                        0: bottom_metadata[24] <= block_coded;
                       11: bottom_metadata[25] <= block_coded;
                       12: bottom_metadata[26] <= block_coded;
                       15: bottom_metadata[27] <= block_coded;
                       16: bottom_metadata[28] <= block_coded;
                       default: begin end
                    endcase
                end
                if (block_index >= (header_transform_8x8 ? 5'd4 : 5'd17)) begin
                    case (chroma_block)
                        0: bottom_metadata[29] <= block_coded;
                        1: bottom_metadata[30] <= block_coded;
                        4: bottom_metadata[31] <= block_coded;
                        5: bottom_metadata[32] <= block_coded;
                        8: bottom_metadata[33] <= block_coded;
                        9: bottom_metadata[34] <= block_coded;
                        default: begin end
                    endcase
                end
            end
            if (pending && retire_ready) pending <= 0;
            if (pixels_valid && pixels_ready && !pixels_error) begin
                if (pixels_plane == 0 && int'(pixels_y) + int'(pixel_count) == 16) begin
                    if (pixels_size8) bottom_pixels[8*pixels_x+:64] <= pixels[448+:64];
                    else bottom_pixels[8*pixels_x+:32] <= pixels[96+:32];
                end
                if (pixels_plane != 0 && pixels_y == 4)
                    bottom_pixels[128 + 64*(int'(pixels_plane)-1) + 8*int'(pixels_x)+:32] <= pixels[96+:32];
                if (pixels_last) pending <= 1;
            end
        end
    end

    assign done_valid = entropy_done && recon_idle;
    assign done_error = entropy_error;

    avc_i_row_cross_entropy #(.MAX_MACROBLOCKS(241)) entropy (
        .clk, .rst, .neighbor_valid, .neighbor_ready, .neighbor_top_available, .neighbor_top_metadata, .event_valid, .event_ready, .event_prefix, .event_prefix_bytes, .event_cabac_start_byte,
        .event_prefix_last, .first_mb, .slice_qpy, .transform_8x8_allowed(1'b1),
        .slice_data_valid, .slice_data_ready, .slice_data, .slice_data_count, .slice_data_last, .slice_data_error(1'b0),
        .header_valid, .header_ready, .mb_address(header_address), .mb_type(header_mb_type), .transform_8x8(header_transform_8x8),
        .intra16_mode(header_i16_mode), .chroma_mode(header_chroma_mode), .cbp_chroma(header_cbp_chroma), .luma_modes(header_luma_modes),
        .cbp_luma(header_cbp_luma), .qp_y(header_qp), .delta_present(), .qp_delta(),
        .block_valid, .block_ready(block_ready && accept_coefficients), .block_index, .block_coded,
        .block_significant(), .block_levels, .block_last, .block_error, .done_valid(entropy_done),
        .done_ready(done_ready && recon_idle), .end_of_slice, .done_error(entropy_error),
        .mb_terminate_valid, .mb_terminate_end, .bits_read, .cod_range, .cod_offset
    );

    avc_uhd_i_row_cross_reconstruct reconstruction (
        .clk, .reset(rst || (entropy_done && entropy_error)), .slice_start(event_valid && event_ready),
        .header_valid, .header_ready, .header_address, .header_transform_8x8, .header_i16_mode,
        .header_top_available(saved_pixel_top_available), .header_top_pixels(saved_pixel_top),
        .header_chroma_mode, .header_luma_modes, .header_qp, .cb_offset, .cr_offset, .i16_weights, .cb_weights,
        .cr_weights, .i8_weights, .block_valid(block_valid && accept_coefficients), .block_ready, .block_index,
        .block_error, .block_last, .block_levels, .pixels_valid, .pixels_ready, .pixels_address, .pixels_plane,
        .pixels_x, .pixels_y, .pixels_size8, .pixels, .pixels_last, .pixels_error, .idle(recon_idle)
    );
endmodule
