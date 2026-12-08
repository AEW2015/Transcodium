// Expose the logical word and surface retirement handshakes for the checker.
module av1_camera_bank_a_packet_tb (
    input  logic clk, rst,
    input  logic frame_start_valid,
    output logic frame_start_ready,
    input  logic [32:0] surface_y, surface_uv,
    input  logic [6:0] order_hint,
    input  logic disable_frame_end_update_cdf,
    input  logic context_update_tile_id,
    input  logic [2:0] loop_filter_sharpness,
    input  logic loop_filter_delta_enabled,
    output logic arvalid,
    input  logic arready,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    output logic [6:0] arid,
    input  logic rvalid,
    output logic rready,
    input  logic [255:0] rdata,
    input  logic [6:0] rid,
    input  logic [1:0] rresp,
    input  logic rlast,
    output logic out_valid,
    input  logic out_ready,
    output logic [7:0] out_byte,
    output logic out_last,
    output logic frame_done_valid,
    input  logic frame_done_ready,
    output logic frame_error,
    output logic [1:0] tile_request_fire, tile_response_fire,
    output logic source_release_fire
);
    av1_camera_bank_a_packet dut (
        .clk, .rst, .frame_start_valid, .frame_start_ready, .surface_y, .surface_uv,
        .order_hint, .disable_frame_end_update_cdf, .context_update_tile_id,
        .loop_filter_sharpness, .loop_filter_delta_enabled,
        .arvalid, .arready, .araddr, .arlen, .arid, .rvalid, .rready, .rdata, .rid, .rresp, .rlast,
        .out_valid, .out_ready, .out_byte, .out_last, .frame_done_valid, .frame_done_ready, .frame_error
    );
    assign tile_request_fire = dut.req_valid & dut.req_ready;
    assign tile_response_fire = dut.rsp_valid & dut.rsp_ready;
    assign source_release_fire = dut.release_surface;
endmodule
