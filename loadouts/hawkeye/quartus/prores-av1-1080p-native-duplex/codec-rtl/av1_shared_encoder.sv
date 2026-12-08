module av1_shared_encoder (
    input logic clk, reset,
    av1_encoder_link.core lanes [2],
    output logic busy, owner,
    output logic reset_context_accepted, reset_context_stream
);
    logic first_eligible, second_eligible;
    logic prefer_second, select_second, start_valid, start_ready;
    logic [1:0] pending_reset, reset_requested, reset_taken;
    logic reset_stream_ready, reset_stream_valid;
    logic pixel_ready, byte_valid, byte_last, error, publish_ready;
    logic [7:0] byte_data;
    logic abort_frame, publish;

    assign reset_requested = pending_reset | {lanes[1].reset_context, lanes[0].reset_context};
    assign reset_stream_valid = |reset_requested;
    assign reset_context_stream = !reset_requested[0];
    assign reset_context_accepted = reset_stream_valid && reset_stream_ready;
    assign reset_taken = reset_context_accepted ? (reset_context_stream ? 2'b10 : 2'b01) : 2'b00;
    assign first_eligible = lanes[0].request && !reset_requested[0];
    assign second_eligible = lanes[1].request && !reset_requested[1];
    assign select_second = second_eligible && (!first_eligible || prefer_second);
    assign start_valid = !busy && (first_eligible || second_eligible);
    assign abort_frame = busy && (owner ? lanes[1].abort_frame : lanes[0].abort_frame);
    assign publish = busy && (owner ? lanes[1].publish : lanes[0].publish);

    always_ff @(posedge clk) begin
        if (reset) begin
            busy <= 0;
            owner <= 0;
            prefer_second <= 0;
            pending_reset <= 0;
        end else begin
            pending_reset <= reset_requested & ~reset_taken;
            if (start_valid && start_ready) begin
                busy <= 1;
                owner <= select_second;
            end
            if (abort_frame || (publish && publish_ready)) begin
                busy <= 0;
                prefer_second <= !owner;
            end
        end
    end

    for (genvar i = 0; i < 2; i++) begin : responses
        wire selected = busy && owner == 1'(i);
        assign lanes[i].grant = start_valid && start_ready && select_second == 1'(i);
        assign lanes[i].pixel_ready = selected && pixel_ready;
        assign lanes[i].byte_valid = selected && byte_valid;
        assign lanes[i].byte_last = selected && byte_last;
        assign lanes[i].byte_data = selected ? byte_data : 8'd0;
        assign lanes[i].publish_ready = selected && publish_ready;
        assign lanes[i].error = selected && error;
    end

    av1_dc_gop1080_two_stream #(.INPUT_BYTES(16), .FUSED_UV(1'b1)) encoder (
        .clk, .rst(reset), .frame_start_valid(start_valid), .frame_stream(select_second),
        .frame_start_ready(start_ready), .stream_reset_valid(reset_stream_valid),
        .stream_reset_id(reset_context_stream), .stream_reset_ready(reset_stream_ready), .byte_stream(),
        .frame_publish_valid(publish), .frame_publish_ok(owner ? lanes[1].publish_ok : lanes[0].publish_ok),
        .frame_publish_ready(publish_ready), .frame_abort(abort_frame),
        .pixel_valid(busy && (owner ? lanes[1].pixel_valid : lanes[0].pixel_valid)), .pixel_ready,
        .pixel(owner ? lanes[1].pixels : lanes[0].pixels),
        .byte_valid, .byte_ready(busy && (owner ? lanes[1].byte_ready : lanes[0].byte_ready)), .byte_data, .byte_last, .error,
        .recon_sb(9'd0), .recon_y(), .recon_u(), .recon_v()
    );
endmodule
