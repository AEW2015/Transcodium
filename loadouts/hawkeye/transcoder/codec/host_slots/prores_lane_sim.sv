module prores_lane_sim (
    input logic clk, memory_clk, reset,
    input logic command_valid, completion_pop, release_valid,
    input logic [31:0] sequence_id, input_length, release_sequence,
    input logic [63:0] pts,
    output logic command_ready, result_valid, quiesced, recovery_required, keyframe,
    output logic [31:0] result_sequence, output_length,
    output logic [63:0] result_pts,
    output logic [7:0] status,
    output logic [1:0] slot_free,
    output logic descriptor_issued, codec_result_valid, host_lease_valid, host_release_accepted,
    output logic [31:0] codec_result_sequence,
    input logic host_access_write,
    input logic [63:0] host_access_address,
    input logic [31:0] host_access_bytes,
    output logic host_access_allowed,
    output logic awvalid, wvalid, bready, arvalid, rready,
    input logic awready, wready, bvalid, arready, rvalid, rlast,
    output logic [63:0] awaddr, araddr,
    output logic [6:0] awid, arid,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    output logic [7:0] arlen,
    input logic [6:0] bid, rid,
    input logic [255:0] rdata
);
    import hawkeye_frame_pkg::*;
    localparam logic [63:0] DDR_BASE = 64'h2000000;
    logic [31:0] stream_epoch;
    frame_command_t descriptor;
    frame_tag_t release_tag;
    frame_completion_t completion;
    wire [63:0] slot = sequence_id[0] ? 64'h400000 : 64'd0;
    assign descriptor = {32'd1, stream_epoch, sequence_id, 32'd3, 32'd4,
                         DDR_BASE + slot, DDR_BASE + slot + 64'hb40000, input_length, 32'd65536,
                         pts, pts, 1'b1, 1'b0};
    assign release_tag = {32'd1, stream_epoch, release_sequence};
    assign {result_sequence, output_length, status, keyframe, result_pts} =
        {completion.tag.sequence_id, completion.output_length, completion.status, completion.keyframe, completion.pts};
    assign codec_result_sequence = lane.codec_result.tag.sequence_id;

    prores_host_slot_lane #(.DDR_BASE(DDR_BASE)) lane (
        .clk, .memory_clk, .reset, .memory_ready(1'b1), .quiesce(1'b0), .persona_epoch(32'd1),
        .stream_reset_valid(1'b0), .stream_reset_ready(), .stream_reset_done(), .stream_epoch,
        .quiesced, .recovery_required, .command(descriptor), .command_valid, .command_ready,
        .completion, .completion_valid(result_valid), .completion_pop,
        .host_release_tag(release_tag), .host_release_valid(release_valid), .host_release_accepted,
        .slot_free, .host_access_write, .host_access_address, .host_access_bytes, .host_access_allowed,
        .host_lease_valid, .descriptor_issued, .codec_result_valid,
        .awvalid, .awready, .awaddr, .awid, .wvalid, .wready, .wdata, .wstrb, .bvalid, .bready, .bresp(2'd0), .bid,
        .arvalid, .arready, .araddr, .arlen, .arid, .rvalid, .rready, .rlast, .rresp(2'd0), .rid, .rdata
    );
endmodule
