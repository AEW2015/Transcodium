// Join the original Annex B byte stream to one native IDR reconstruction lane.
module sony_au0_ingress_tb (
    input logic clk, rst,
    input logic byte_valid, byte_last,
    input logic [7:0] byte_data,
    output logic byte_ready,
    input logic signed [6:0] cb_offset, cr_offset,
    input logic [127:0] i16_weights, cb_weights, cr_weights,
    input logic [511:0] i8_weights,
    input logic accept_coefficients,
    output logic header_accepted,
    output logic [15:0] header_first_mb,
    output logic [7:0] header_pps_id,
    output logic [5:0] header_qp,
    output logic [4:0] header_cabac_start,
    output logic [2:0] ingress_error,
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
    logic event_valid, event_ready, event_prefix_last;
    logic [2:0] event_error;
    logic [4:0] event_nal_type, event_prefix_bytes;
    logic [143:0] event_prefix;
    logic event_transform8x8;
    logic core_valid, core_ready, slice_is_idr, slice_supported, forwarding;
    logic slice_data_valid, slice_data_ready, decoder_data_ready, slice_data_last, slice_data_error;
    logic [1:0] slice_data_count;
    logic [23:0] slice_data;
    logic [1:0] transform8x8;
    logic [15:0] active_first_mb;

    assign slice_is_idr = event_nal_type == 5;
    assign slice_supported = header_pps_id[7:1] == 7'd1 && transform8x8[header_pps_id[0]];
    assign core_valid = event_valid && slice_is_idr && event_error == 0 && slice_supported;
    assign event_ready = !core_valid || core_ready;
    assign header_accepted = core_valid && core_ready;
    assign slice_data_ready = !forwarding || decoder_data_ready;

    always_ff @(posedge clk) begin
        if (rst) begin
            ingress_error <= '0;
            transform8x8 <= '0;
            active_first_mb <= '0;
            forwarding <= 0;
        end else if (event_valid && event_ready) begin
            forwarding <= header_accepted;
            if (event_error != 0)
                ingress_error <= event_error;
            else if (event_nal_type == 8 && header_pps_id[7:1] == 7'd1)
                transform8x8[header_pps_id[0]] <= event_transform8x8;
            else if ((slice_is_idr && !slice_supported) || event_nal_type == 1)
                ingress_error <= 3'd7;
            if (header_accepted)
                active_first_mb <= header_first_mb;
        end
    end

    // The other ingress fields are covered by its standalone header scoreboard.
    /* verilator lint_off PINMISSING */
    ingress_tb ingress (
        .clk, .reset(rst), .byte_valid, .byte_ready, .byte_data, .byte_last,
        .event_valid, .event_ready, .event_error, .event_nal_type, .event_transform8x8,
        .event_pps_id(header_pps_id), .event_first_mb(header_first_mb), .event_slice_qp_y(header_qp),
        .event_cabac_start_byte(header_cabac_start), .event_prefix, .event_prefix_bytes, .event_prefix_last,
        .slice_data_valid, .slice_data_ready, .slice_data, .slice_data_count, .slice_data_last, .slice_data_error
    );
    /* verilator lint_on PINMISSING */

    sony_native_row_pixels_tb reconstruction (
        .clk, .rst, .event_valid(core_valid), .event_ready(core_ready), .event_prefix, .event_prefix_bytes,
        .event_cabac_start_byte(header_cabac_start), .event_prefix_last,
        .first_mb(header_accepted ? header_first_mb : active_first_mb), .slice_qpy(header_qp),
        .slice_data_valid(slice_data_valid && forwarding), .slice_data_ready(decoder_data_ready),
        .slice_data, .slice_data_count, .slice_data_last, .slice_data_error(slice_data_error && forwarding),
        .cb_offset, .cr_offset, .i16_weights, .cb_weights, .cr_weights, .i8_weights, .accept_coefficients,
        .pixels_valid, .pixels_ready, .pixels_address, .pixels_plane, .pixels_x, .pixels_y, .pixels_size8,
        .pixels, .pixels_last, .pixels_error, .done_valid, .done_ready, .end_of_slice, .done_error,
        .mb_terminate_valid, .mb_terminate_end, .bits_read, .cod_range, .cod_offset
    );
endmodule
