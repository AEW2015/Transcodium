// Decode only. The surrounding donor surface adapter owns the two UHD
// references and completes the AU after all accepted memory operations retire.
module uhd_transcode #(
    parameter int PLANAR_BYTES = 8,
    parameter bit SPATIAL_CTU = 1
) (
    input  logic clk, rst,
    input  logic s_valid, s_last,
    input  logic [7:0] s_data,
    output logic s_ready,
    output logic byte_valid, byte_last,
    input  logic byte_ready,
    output logic [7:0] byte_data,
    output logic done_valid,
    input  logic done_ready,
    output logic [7:0] status,
    input  logic [8:0] recon_sb,
    output logic [7:0] recon_y, recon_u, recon_v,
    output logic decoded_fire, scaled_fire,
    output logic [23:0] decoded_addr,
    output logic [8*PLANAR_BYTES-1:0] decoded_pixels,
    output logic [2*PLANAR_BYTES-1:0] scaled_pixel,
    input  logic [8*PLANAR_BYTES-1:0] external_ref_sample,
    input  logic external_ref_valid, external_write_ready,
    output logic external_ref_ready, external_write_valid,
    output logic [23:0] external_ref_addr
);
    logic complete, pixel_valid, decoder_done, decoder_input_ready, predicted;
    logic [7:0] decoder_status;
    logic running, reference_available, pixel_ready;

    assign running = !rst && !complete;
    assign reference_available = !predicted || external_ref_valid;
    assign s_ready = running && decoder_input_ready;
    assign pixel_ready = running && external_write_ready && reference_available;
    assign external_ref_ready = running && pixel_valid && predicted && external_write_ready;
    assign external_write_valid = running && pixel_valid && reference_available;
    assign decoded_fire = pixel_valid && pixel_ready;
    assign done_valid = !rst && complete;
    assign {byte_valid, byte_last, byte_data, scaled_fire, scaled_pixel, recon_y, recon_u, recon_v} = '0;

    hevc_annexb_ctu #(
        .UHD_PROFILE(1), .PIXELS_PER_BEAT(PLANAR_BYTES), .SPATIAL_CTU(SPATIAL_CTU),
        .INTEGER_MOTION(0)
    ) decoder (
        .clk, .rst, .s_valid(s_valid && running), .s_last, .s_data, .s_ready(decoder_input_ready),
        .ref_addr(external_ref_addr), .ref_sample(external_ref_sample),
        .pixel_valid, .pixel_ready, .pixel_addr(decoded_addr), .pixel_sample(decoded_pixels),
        .done_valid(decoder_done), .done_ready(running), .status(decoder_status),
        .slice_qp(), .slice_poc(), .slice_inter(predicted), .cabac_bits_used(), .cabac_bytes_received()
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            complete <= 0;
            status <= 0;
        end else if (running && decoder_done) begin
            complete <= 1;
            status <= decoder_status;
        end else if (done_valid && done_ready)
            complete <= 0;
    end
endmodule
