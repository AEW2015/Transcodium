// Test composition for one live decoder reused across eight original IDR slices.
module sony_au0_serial_picture_tb (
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
    output logic busy, protocol_fault, done_valid,
    input logic done_ready,
    output logic done_error,
    output logic [31:0] done_epoch,
    output logic [32:0] done_base,
    output logic [15:0] done_handle,
    output logic [7:0] retired_slices
);
    logic slice_active, codec_done_valid;
    logic [15:0] slice_first_mb, final_pixel_mb;
    logic [7:0] lane_pixels_valid, lane_pixels_ready, lane_done_valid, lane_done_ready;
    wire [2:0] lane = slice_index[2:0];
    wire launched = start_valid && start_ready;
    wire admit_slice = busy && !slice_active && !slice_index[3];
    wire codec_done_ready = slice_active && lane_done_ready[lane];

    assign pixels_ready = slice_active && pixel_output_enable && lane_pixels_ready[lane];
    assign lane_pixels_valid = (slice_active && pixels_valid && pixel_output_enable) ? (8'b1 << lane) : '0;
    assign lane_done_valid = (slice_active && codec_done_valid) ? (8'b1 << lane) : '0;
    assign codec_done_accepted = codec_done_valid && codec_done_ready;

    always_ff @(posedge clk) begin
        if (rst || launched) begin
            slice_index <= 0;
            slice_active <= 0;
            final_pixel_mb <= 0;
        end else if (header_accepted) begin
            slice_active <= 1;
            slice_first_mb <= header_first_mb;
            final_pixel_mb <= header_first_mb;
        end else begin
            if (pixels_valid && pixels_ready && pixels_last) final_pixel_mb <= pixels_address;
            if (codec_done_accepted) begin
                slice_active <= 0;
                slice_index <= slice_index + 1'b1;
            end
        end
    end

    sony_au0_live_pps_tb decoder (
        .clk, .rst, .admit_slice, .byte_valid, .byte_last, .byte_data, .byte_ready,
        .pps_loaded, .pps_load_error, .pps_weight_valid, .observed_pps, .pps_weight_value,
        .pps_scaling_start, .pps_scaling_end, .pps_weight_list, .pps_weight_index, .pps_cb_offset, .pps_cr_offset,
        .accept_coefficients, .header_accepted, .header_first_mb, .header_pps_id, .header_qp, .header_cabac_start,
        .ingress_error, .pixels_valid, .pixels_ready, .pixels_address, .pixels_plane, .pixels_x, .pixels_y,
        .pixels_size8, .pixels, .pixels_last, .pixels_error, .done_valid(codec_done_valid), .done_ready(codec_done_ready),
        .end_of_slice, .done_error(codec_error), .mb_terminate_valid, .mb_terminate_end, .bits_read, .cod_range, .cod_offset
    );

    avc_uhd_au0_picture_surface picture (
        .clk, .reset(rst), .memory_idle, .start_valid, .start_ready, .current_epoch, .surface_base, .surface_handle,
        .decoder_epoch({8{done_epoch}}), .pixels_valid(lane_pixels_valid), .pixels_ready(lane_pixels_ready),
        .pixels_address({8{pixels_address}}), .pixels_plane({8{pixels_plane}}), .pixels_x({8{pixels_x}}),
        .pixels_y({8{pixels_y}}), .pixels_size8({8{pixels_size8}}), .pixels({8{pixels}}),
        .pixels_last({8{pixels_last}}), .pixels_error({8{pixels_error}}),
        .decoder_done_valid(lane_done_valid), .decoder_done_error({8{codec_error}}), .decoder_positive_end({8{end_of_slice}}),
        .decoder_done_ready(lane_done_ready), .decoder_first_mb({8{slice_first_mb}}), .decoder_last_mb({8{final_pixel_mb}}),
        .awvalid, .awready, .awaddr, .awid, .wvalid, .wready, .wdata, .wstrb, .bvalid, .bready, .bresp, .bid,
        .busy, .protocol_fault, .done_valid, .done_ready, .done_error, .done_epoch, .done_base, .done_handle, .retired_slices
    );
endmodule
