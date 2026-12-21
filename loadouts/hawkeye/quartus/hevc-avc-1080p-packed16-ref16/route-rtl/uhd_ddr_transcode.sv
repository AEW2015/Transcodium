// Spatial HEVC -> AV1 plus two external UHD I420 surfaces. Codec and AXI
// master share clk. rst is shared with the AXI slave, flush is session-local.
module uhd_ddr_transcode (
    input logic clk, rst, flush, memory_ready,
    input logic s_valid, s_last, input logic [7:0] s_data, output logic s_ready,
    output logic byte_valid, byte_last, output logic [7:0] byte_data, input logic byte_ready,
    output logic done_valid, input logic done_ready, output logic [7:0] status,
    input logic [8:0] recon_sb, output logic [7:0] recon_y, recon_u, recon_v,
    output logic decoded_fire,scaled_fire, output logic [23:0] decoded_addr,
    output logic [63:0] decoded_pixels, output logic [15:0] scaled_pixel,
    output logic observed_ref_fire, observed_ref_wait, observed_write_wait,
    output logic [63:0] observed_ref_sample,
    output logic reference_valid, committed_bank, recovery_required, bus_idle,
    output logic [31:0] writes_accepted, reads_returned, writes_retired, commits,
    output logic arvalid, input logic arready, output logic [32:0] araddr,
    output logic [6:0] arid, output logic [7:0] arlen, output logic [2:0] arsize,
    output logic [1:0] arburst, output logic arlock, output logic [3:0] arqos,
    output logic [2:0] arprot, output logic [13:0] aruser,
    input logic rvalid, rlast, output logic rready, input logic [1:0] rresp,
    input logic [6:0] rid, input logic [255:0] rdata,
    output logic awvalid, input logic awready, output logic [32:0] awaddr,
    output logic [6:0] awid, output logic [7:0] awlen, output logic [2:0] awsize,
    output logic [1:0] awburst, output logic awlock, output logic [3:0] awqos,
    output logic [2:0] awprot, output logic [13:0] awuser,
    output logic wvalid, input logic wready, output logic [255:0] wdata,
    output logic [31:0] wstrb, output logic wlast, input logic bvalid,
    output logic bready, input logic [1:0] bresp, input logic [6:0] bid
);
    logic external_ref_ready, external_write_valid, external_ref_valid, external_write_ready;
    logic [127:0] external_ref_sample, packed_decoded_pixels;
    logic [31:0] packed_scaled_pixel;
    logic codec_done_valid, codec_done_ready, codec_reset, session_active;
    logic [7:0] codec_status;
    logic codec_s_ready, codec_byte_valid, codec_byte_last;
    wire au_start=s_valid && s_ready;
    assign s_ready=session_active && codec_s_ready;
    assign byte_valid=session_active && codec_byte_valid;
    assign byte_last=byte_valid && codec_byte_last;
    assign observed_ref_fire=external_ref_ready && external_ref_valid;
    assign observed_ref_wait=external_ref_ready && !external_ref_valid;
    assign observed_write_wait=external_write_valid && !external_write_ready;
    assign observed_ref_sample=external_ref_sample[63:0];
    assign decoded_pixels=packed_decoded_pixels[63:0];
    assign scaled_pixel=packed_scaled_pixel[15:0];
    assign arid=0; assign awid=0; assign awlen=0;
    assign arsize=5; assign awsize=5; assign arburst=1; assign awburst=1; assign wlast=1;
    assign arlock=0; assign awlock=0; assign arqos=0; assign awqos=0;
    assign arprot=0; assign awprot=0; assign aruser=0; assign awuser=0;
    uhd_surface_axi #(.PLANAR_BYTES(16)) surfaces (.decoded_pixels(packed_decoded_pixels), .*);
    uhd_transcode #(.PLANAR_BYTES(16), .SPATIAL_CTU(1)) codec (
        .clk,.rst(codec_reset),.s_valid(s_valid && session_active),.s_last,.s_data,.s_ready(codec_s_ready),
        .byte_valid(codec_byte_valid),.byte_last(codec_byte_last),.byte_data,.byte_ready(byte_ready && session_active),
        .done_valid(codec_done_valid),.done_ready(codec_done_ready),.status(codec_status),
        .recon_sb,.recon_y,.recon_u,.recon_v,.decoded_fire,.scaled_fire,.decoded_addr,.decoded_pixels(packed_decoded_pixels),.scaled_pixel(packed_scaled_pixel),
        .external_ref_sample,.external_ref_valid,.external_ref_ready,.external_write_valid,.external_write_ready,
        .external_ref_addr()
    );
endmodule
