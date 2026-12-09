    localparam logic [32:0] HD_BASE = 33'h1fe000000;
    localparam logic [31:0] AV1_LEASE = 32'd1;
    logic source_ready, encoder_ready, encoder_error, packet_done, packet_slot, encoding;
    logic [31:0] packet_lease;

    assign start_ready = source_ready && !encoding;
    assign av1_start = scale_done_valid && !scale_done_error && encoder_ready && !encoding;
    assign av1_done_valid = packet_done;
    assign av1_error = encoder_error || (packet_done && (packet_slot || packet_lease != AV1_LEASE));
    assign av1_stripe_retire = encoder.retire_stripe;
    assign av1_stripe_index = encoder.retired_stripe;
    assign av1_left_tile_bytes = encoder.packet.frame_encoder.tile_length[0];
    assign av1_right_tile_bytes = encoder.packet.frame_encoder.tile_length[1];

    always_ff @(posedge clk) begin
        if (rst) encoding <= 0;
        else if (av1_start) encoding <= 1;
        else if (av1_done_valid && av1_done_ready) encoding <= 0;
    end

    sony_au0_serial_scale_tb source (
        .start_valid(start_valid && !encoding), .start_ready(source_ready),
        .scale_done_ready(av1_start || scale_done_error), .*
    );

    av1_camera_stripe_packet #(.FRAME_CAPACITY(131057)) encoder (
        .clk, .rst, .abort_frame(1'b0), .frame_start_valid(av1_start), .frame_start_ready(encoder_ready),
        .stripes_fenced(17'h1ffff), .surface_slot(1'b0), .surface_lease(AV1_LEASE),
        .surface_y(HD_BASE), .surface_uv(HD_BASE + 33'd2073600),
        .order_hint(7'd0), .disable_frame_end_update_cdf(1'b0), .context_update_tile_id(1'b0),
        .loop_filter_sharpness(3'd0), .loop_filter_delta_enabled(1'b1),
        .arvalid(av1_arvalid), .arready(av1_arready), .araddr(av1_araddr), .arlen(av1_arlen), .arid(av1_arid),
        .rvalid(av1_rvalid), .rready(av1_rready), .rdata(av1_rdata), .rid(av1_rid), .rresp(av1_rresp), .rlast(av1_rlast),
        .out_valid(av1_byte_valid), .out_ready(av1_byte_ready), .out_byte(av1_byte), .out_last(av1_byte_last),
        .frame_done_valid(packet_done), .frame_done_ready(av1_done_ready), .frame_done_slot(packet_slot),
        .frame_done_lease(packet_lease), .frame_error(encoder_error)
    );
endmodule
