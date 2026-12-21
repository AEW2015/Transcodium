// Apply the original packet BFM to the automatically advancing stripe source.
module av1_camera_bank_a_packet_tb (
    input logic clk, rst,
    input logic frame_start_valid,
    output logic frame_start_ready,
    input logic [32:0] surface_y, surface_uv,
    input logic [6:0] order_hint,
    input logic disable_frame_end_update_cdf,
    input logic context_update_tile_id,
    input logic [2:0] loop_filter_sharpness,
    input logic loop_filter_delta_enabled,
    output logic arvalid,
    input logic arready,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    output logic [6:0] arid,
    input logic rvalid,
    output logic rready,
    input logic [255:0] rdata,
    input logic [6:0] rid,
    input logic [1:0] rresp,
    input logic rlast,
    output logic out_valid,
    input logic out_ready,
    output logic [7:0] out_byte,
    output logic out_last,
    output logic frame_done_valid,
    input logic frame_done_ready,
    output logic frame_error,
    output logic [1:0] tile_request_fire, tile_response_fire,
    output logic source_release_fire,
    output logic stripe_activated, stripe_waiting
);
    logic [31:0] offered_lease, captured_lease, done_lease;
    logic done_slot;
    av1_camera_stripe_packet dut (
        .clk, .rst, .frame_start_valid, .frame_start_ready,
        .surface_slot(offered_lease[0]), .surface_lease(offered_lease), .surface_y, .surface_uv,
        .order_hint, .disable_frame_end_update_cdf, .context_update_tile_id,
        .loop_filter_sharpness, .loop_filter_delta_enabled, .arvalid, .arready, .araddr, .arlen, .arid,
        .rvalid, .rready, .rdata, .rid, .rresp, .rlast, .out_valid, .out_ready, .out_byte, .out_last,
        .frame_done_valid, .frame_done_ready, .frame_done_slot(done_slot), .frame_done_lease(done_lease),
        .frame_error
    );
    assign tile_request_fire = dut.tile_req_valid & dut.tile_req_ready;
    assign tile_response_fire = dut.tile_rsp_valid & dut.tile_rsp_ready;
    assign source_release_fire = dut.packet_retire;
    assign stripe_activated = dut.state == 3'd1 && dut.serve_start_ready;
    assign stripe_waiting = dut.state == 3'd1 && !dut.serve_start_ready;
    always_ff @(posedge clk) begin
        if (rst) begin
            offered_lease <= 32'd1;
            captured_lease <= '0;
        end else begin
            if (frame_start_valid && frame_start_ready) begin
                captured_lease <= offered_lease;
                offered_lease <= offered_lease + 1'b1;
            end
            if (frame_done_valid && (done_slot != captured_lease[0] || done_lease != captured_lease))
                $fatal(1, "retired the wrong camera surface lease");
        end
    end
endmodule
