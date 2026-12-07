`timescale 1ns/1ps

module scale_encode_hd (
    input logic clk, reset,
    input logic s_valid,
    output logic s_ready,
    input logic [31:0] s_data,
    output logic byte_valid,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last, keyframe, error,
    output logic scaled_accept,
    output logic [15:0] scaled_data
);
    logic scale_valid;
    logic [15:0] scale_data;
    logic pixel_valid, pixel_ready;
    assign scaled_accept = pixel_valid && pixel_ready;

    nv12_down2 #(.PACKED_LUMA(1)) scaler (
        .clk, .rst(reset), .s_valid, .s_ready, .s_data,
        .m_valid(scale_valid), .m_ready(pixel_ready), .m_data(scale_data),
        .m_uv(), .m_last()
    );
    assign pixel_valid = scale_valid;
    assign scaled_data = scale_data;

    color_hd_spatial #(.INTER_RESIDUALS(1), .EXACT_RATE(1)) encoder (
        .clk, .reset, .pixel_valid, .pixel_ready, .pixel_data(scaled_data), .force_key(1'b0),
        .addressed_valid(1'b0), .addressed_end(1'b0), .addressed_ready(),
        .addressed_plane(2'd0), .addressed_block(11'd0), .addressed_data(32'd0),
        .byte_valid, .byte_ready, .byte_data, .byte_last, .keyframe, .error,
        .recon_address(11'd0), .recon_block()
    );
endmodule
