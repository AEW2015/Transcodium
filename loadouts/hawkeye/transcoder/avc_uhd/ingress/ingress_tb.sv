module ingress_tb (
    input logic clk, reset, byte_valid, byte_last,
    output logic byte_ready,
    input logic [7:0] byte_data,
    input logic event_ready,
    output logic event_valid,
    output logic [2:0] event_error,
    output logic [4:0] event_nal_type,
    output logic [1:0] event_nal_ref_idc,
    output logic [4:0] event_sps_id,
    output logic [7:0] event_pps_id, event_profile, event_level,
    output logic [8:0] event_width_mbs, event_height_mbs,
    output logic [4:0] event_frame_num_bits, event_poc_bits, event_max_refs,
    output logic event_cabac, event_transform8x8, event_scaling_matrix,
    output logic [15:0] event_first_mb, event_frame_num, event_idr_id, event_poc_lsb,
    output logic [3:0] event_slice_type,
    output logic signed [6:0] event_init_qp_minus26, event_slice_qp_delta,
    output logic [5:0] event_slice_qp_y,
    output logic [1:0] event_cabac_init_idc, event_deblock_idc,
    output logic event_direct_spatial_mv,
    output logic [4:0] event_refs_l0_minus1, event_refs_l1_minus1,
    output logic event_no_output_prior, event_long_term_reference,
    output logic signed [3:0] event_alpha_offset_div2, event_beta_offset_div2,
    output logic [4:0] event_cabac_start_byte, event_prefix_bytes,
    output logic [143:0] event_prefix,
    output logic event_prefix_last,
    output logic slice_data_valid,
    input logic slice_data_ready,
    output logic slice_data_last, slice_data_error,
    output logic [1:0] slice_data_count,
    output logic [23:0] slice_data,
    output logic take_token, nal_start, nal_end, au_end, framing_error,
    output logic [7:0] nal_header,
    output logic [1:0] rbsp_count,
    output logic [23:0] rbsp_data
);
    logic token_valid, token_ready;
    assign take_token = token_valid && token_ready;
    avc_annexb_rbsp framer (.*);
    avc_header_prefix headers (.*);
endmodule
