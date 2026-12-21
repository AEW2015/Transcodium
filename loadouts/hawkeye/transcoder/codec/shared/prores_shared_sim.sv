module prores_shared_sim (
    input logic clk, memory_clk, reset,
    input logic [1:0] command_valid, force_keyframe, release_valid,
    output logic [1:0] command_ready, quiesced, recovery_required, result_valid, keyframe,
    input logic [31:0] sequence_id [2], input_length [2], release_sequence [2],
    input logic [63:0] pts [2],
    output logic [31:0] result_sequence [2], output_length [2],
    output logic [7:0] status [2],
    output logic [1:0] awvalid, wvalid, bready, arvalid, rready,
    input logic [1:0] awready, wready, bvalid, arready, rvalid, rlast,
    output logic [63:0] awaddr [2], araddr [2],
    output logic [6:0] awid [2], arid [2],
    output logic [255:0] wdata [2],
    output logic [31:0] wstrb [2],
    output logic [7:0] arlen [2],
    input logic [6:0] bid [2], rid [2],
    input logic [1:0] bresp [2], rresp [2],
    input logic [255:0] rdata [2],
    output logic [1:0] read_started, read_slot, granted, publish_accepted,
    output logic [1:0] pixel_transferred, last_byte_transferred,
    output logic encoder_busy, encoder_owner, context_reset_accepted, context_reset_stream
);
    import hawkeye_frame_pkg::*;
`ifdef HAWKEYE_TWO_SLOTS
    localparam bit TWO_SLOTS = 1;
`else
    localparam bit TWO_SLOTS = 0;
`endif
    av1_encoder_link links[2]();

    av1_shared_encoder shared_encoder (
        .clk, .reset, .lanes(links), .busy(encoder_busy), .owner(encoder_owner),
        .reset_context_accepted(context_reset_accepted), .reset_context_stream(context_reset_stream)
    );

    for (genvar stream = 0; stream < 2; stream++) begin : streams
        localparam logic [63:0] DDR_BASE = (64'(stream) + 1'b1) << 25;
        frame_command_t command;
        frame_tag_t release_tag;
        persona_result_t result;

        wire [63:0] slot_offset = TWO_SLOTS && sequence_id[stream][0] ? 64'h400000 : 64'd0;
        assign command = {32'd1, 32'(stream), sequence_id[stream], 32'd3, 32'd4,
                          DDR_BASE + slot_offset, DDR_BASE + 64'hb40000 + slot_offset, input_length[stream], 32'd65536,
                          pts[stream], pts[stream], 1'b1, 1'b0};
        assign release_tag = {32'd1, 32'(stream), release_sequence[stream]};
        assign result_sequence[stream] = result.tag.sequence_id;
        assign output_length[stream] = result.output_length;
        assign status[stream] = result.status;
        assign keyframe[stream] = result.keyframe;
        assign granted[stream] = links[stream].grant;
        assign publish_accepted[stream] = links[stream].publish && links[stream].publish_ready;
        assign pixel_transferred[stream] = links[stream].pixel_valid && links[stream].pixel_ready;
        assign last_byte_transferred[stream] = links[stream].byte_valid && links[stream].byte_ready &&
                                               links[stream].byte_last;

`ifdef HAWKEYE_ASYMMETRIC_DECODE
        prores_asymmetric_lane #(.DDR_BASE(DDR_BASE), .FOUR_WORKERS(stream == 1)) lane (
`elsif HAWKEYE_TWO_SLOTS
        prores_two_slot_lane #(.DDR_BASE(DDR_BASE)) lane (
`else
        prores_av1_shared_lane #(.DDR_BASE(DDR_BASE)) lane (
`endif
            .clk, .memory_clk, .reset, .memory_ready(1'b1), .quiesce(1'b0), .quiesced(quiesced[stream]),
            .recovery_required(recovery_required[stream]), .encoder_link(links[stream]),
            .read_started(read_started[stream]), .read_slot(read_slot[stream]),
            .command, .command_valid(command_valid[stream]), .command_ready(command_ready[stream]),
            .force_keyframe(force_keyframe[stream]), .result, .result_valid(result_valid[stream]),
            .release_valid(release_valid[stream]), .release_tag,
            .awvalid(awvalid[stream]), .awready(awready[stream]), .awaddr(awaddr[stream]), .awid(awid[stream]),
            .wvalid(wvalid[stream]), .wready(wready[stream]), .wdata(wdata[stream]), .wstrb(wstrb[stream]),
            .bvalid(bvalid[stream]), .bready(bready[stream]), .bresp(bresp[stream]), .bid(bid[stream]),
            .arvalid(arvalid[stream]), .arready(arready[stream]), .araddr(araddr[stream]), .arlen(arlen[stream]),
            .arid(arid[stream]), .rvalid(rvalid[stream]), .rready(rready[stream]), .rlast(rlast[stream]),
            .rresp(rresp[stream]), .rid(rid[stream]), .rdata(rdata[stream])
        );
    end
endmodule
