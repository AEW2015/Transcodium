// Host control seam for the existing two-slot ProRes lane. The host must
// submit a descriptor after its compressed H2D transfer has been fenced.
module prores_host_slot_lane #(
    parameter logic [63:0] DDR_BASE = 0
) (
    input logic clk, memory_clk, reset, memory_ready, quiesce,
    input logic [31:0] persona_epoch,
    input logic stream_reset_valid,
    output logic stream_reset_ready, stream_reset_done,
    output logic [31:0] stream_epoch,
    output logic quiesced, recovery_required,
    input hawkeye_frame_pkg::frame_command_t command,
    input logic command_valid,
    output logic command_ready,
    output hawkeye_frame_pkg::frame_completion_t completion,
    output logic completion_valid,
    input logic completion_pop,
    input hawkeye_frame_pkg::frame_tag_t host_release_tag,
    input logic host_release_valid,
    output logic host_release_accepted,
    output logic [1:0] slot_free,
    input logic host_access_write,
    input logic [63:0] host_access_address,
    input logic [31:0] host_access_bytes,
    output logic host_access_allowed, host_lease_valid,
    output logic descriptor_issued, codec_result_valid,
    output logic awvalid, wvalid, bready, arvalid, rready,
    input logic awready, wready, bvalid, arready, rvalid, rlast,
    output logic [63:0] awaddr, araddr,
    output logic [6:0] awid, arid,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    output logic [7:0] arlen,
    input logic [6:0] bid, rid,
    input logic [1:0] bresp, rresp,
    input logic [255:0] rdata
);
    import hawkeye_frame_pkg::*;
    localparam logic [63:0] SlotBytes = 64'h400000, PacketBytes = 64'h3fff80;
    localparam logic [63:0] OutputOffset = 64'hb40000, OutputBytes = 64'h10000;
    av1_encoder_link links [2] ();
    frame_command_t codec_command;
    persona_result_t codec_result;
    frame_tag_t lease_tag, release_tag, gate_release_tag;
    logic [31:0] lease_bytes;
    logic codec_valid, codec_ready, force_keyframe, codec_quiesced, stream_idle, encoder_busy;

    wire pop = completion_pop && completion_valid && !host_lease_valid;
    wire discard_pop = pop && completion.status == BAD_RESULT;
    assign gate_release_tag = discard_pop ? completion.tag : host_release_tag;
    wire [63:0] output_base = DDR_BASE + OutputOffset + (lease_tag.sequence_id[0] ? SlotBytes : 64'd0);
    wire [63:0] output_end = output_base + ((64'(lease_bytes) + 3) & ~64'd3);
    wire input_slot = host_access_address >= DDR_BASE + SlotBytes;
    wire [63:0] input_start = DDR_BASE + (input_slot ? SlotBytes : 64'd0);
    wire [63:0] input_end = input_start + PacketBytes;
    wire [64:0] access_end = {1'b0, host_access_address} + {33'b0, host_access_bytes};
    wire permit_upload = !quiesce && !recovery_required && slot_free[input_slot] &&
                         host_access_address >= input_start && access_end <= {1'b0, input_end};
    wire permit_fetch = host_lease_valid && host_access_address >= output_base && access_end <= {1'b0, output_end};

    assign descriptor_issued = codec_valid && codec_ready;
    assign quiesced = stream_idle && codec_quiesced && !encoder_busy;
    assign host_access_allowed = !reset && memory_ready && host_access_bytes != 0 && host_access_address[1:0] == 0 &&
                                 (host_access_write ? permit_upload : permit_fetch);

    always_ff @(posedge clk) begin
        if (reset) begin
            host_lease_valid <= 0;
        end else begin
            if (host_release_accepted)
                host_lease_valid <= 0;
            if (pop && completion.status == FRAME_OK && completion.output_length != 0) begin
                host_lease_valid <= 1;
                lease_tag <= completion.tag;
                lease_bytes <= completion.output_length;
            end
        end
    end

    frame_gate_two_slots #(.INPUT_BASE(DDR_BASE), .OUTPUT_BASE(DDR_BASE + OutputOffset),
                           .SLOT_STRIDE(SlotBytes), .INPUT_BYTES(PacketBytes), .OUTPUT_BYTES(OutputBytes)) gate (
        .clk, .reset_n(!reset), .admission_open(memory_ready && !quiesce && !recovery_required),
        .persona_epoch, .persona_random_access_required(1'b1), .random_access_completed(),
        .stream_reset_valid, .stream_reset_ready, .stream_reset_done, .stream_epoch,
        .stream_backend_idle(codec_quiesced && !encoder_busy), .stream_idle, .slot_free,
        .command, .command_valid, .command_ready, .persona_command(codec_command),
        .persona_command_valid(codec_valid), .persona_command_ready(codec_ready), .force_keyframe,
        .persona_result(codec_result), .persona_result_valid(codec_result_valid),
        .fence_tag(codec_result.tag), .fence_valid(codec_result_valid),
        .completion, .completion_valid, .completion_ready(pop), .host_release_tag(gate_release_tag),
        .host_release_valid(discard_pop || (host_release_valid && host_lease_valid && host_release_tag == lease_tag)),
        .persona_release_tag(release_tag), .persona_release_valid(host_release_accepted)
    );
    prores_two_slot_lane #(.DDR_BASE(DDR_BASE)) codec (
        .clk, .memory_clk, .reset, .memory_ready, .quiesce(1'b0), .quiesced(codec_quiesced), .recovery_required,
        .encoder_link(links[0]), .read_started(), .read_slot(), .command(codec_command), .command_valid(codec_valid),
        .command_ready(codec_ready), .force_keyframe, .result(codec_result), .result_valid(codec_result_valid),
        .release_valid(host_release_accepted), .release_tag,
        .awvalid, .awready, .awaddr, .awid, .wvalid, .wready, .wdata, .wstrb,
        .bvalid, .bready, .bresp, .bid, .arvalid, .arready, .araddr, .arlen, .arid,
        .rvalid, .rready, .rlast, .rresp, .rid, .rdata
    );
    assign links[1].request = 0;
    assign links[1].pixel_valid = 0;
    assign links[1].pixels = 0;
    assign links[1].byte_ready = 0;
    assign links[1].abort_frame = 0;
    assign links[1].publish = 0;
    assign links[1].publish_ok = 0;
    assign links[1].reset_context = 0;
    av1_shared_encoder encoder (.clk, .reset, .lanes(links), .busy(encoder_busy), .owner(),
                               .reset_context_accepted(), .reset_context_stream());
endmodule
