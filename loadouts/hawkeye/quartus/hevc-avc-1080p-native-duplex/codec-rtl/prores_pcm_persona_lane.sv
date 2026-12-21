// Two independently owned input, HD and output slots for one ProRes stream.
// The low sequence bit selects the slot. Old output leases survive later
// accepts until a matching release returns from the consumer.
module prores_pcm_persona_lane #(
    parameter logic [63:0] DDR_BASE = 0
) (
    input logic clk, memory_clk, reset, memory_ready, quiesce,
    output logic quiesced, recovery_required,
    input hawkeye_frame_pkg::frame_command_t command,
    input logic command_valid,
    output logic command_ready,
    input logic force_keyframe,
    output hawkeye_frame_pkg::persona_result_t result,
    output logic result_valid,
    input logic release_valid,
    input hawkeye_frame_pkg::frame_tag_t release_tag,
    output logic awvalid,
    input logic awready,
    output logic [63:0] awaddr,
    output logic [6:0] awid,
    output logic wvalid,
    input logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic bvalid,
    output logic bready,
    input logic [1:0] bresp,
    input logic [6:0] bid,
    output logic arvalid,
    input logic arready,
    output logic [63:0] araddr,
    output logic [7:0] arlen,
    output logic [6:0] arid,
    input logic rvalid,
    output logic rready,
    input logic rlast,
    input logic [1:0] rresp,
    input logic [6:0] rid,
    input logic [255:0] rdata
);
    import hawkeye_frame_pkg::*;
    localparam logic [63:0] DONOR_BASE = 64'h102000000;
    localparam logic [23:0] SLOT_SIZE = 24'h400000;
    localparam logic [24:0] OUTPUT0 = 25'h1000000, OUTPUT1 = 25'h1500000;

    logic [1:0] busy, bad_buffer, output_leases;
    logic stage_fault, failed_picture, processing;
    frame_tag_t tags [2];
    logic [31:0] leases [2], next_lease;
    logic accept, issue, slot, release_slot, release_accepted, descriptor_valid;
    logic stage_ready, stage_quiesced, stage_done, stage_done_slot;
    logic [7:0] stage_status;
    logic [22:0] stage_bytes;
    logic [23:0] slot_offset;
    logic [24:0] output_offset;
    logic [32:0] stage_awaddr, stage_araddr;

    assign slot = command.tag.sequence_id[0];
    assign release_slot = release_tag.sequence_id[0];
    assign slot_offset = slot ? SLOT_SIZE : 24'd0;
    assign output_offset = slot ? OUTPUT1 : OUTPUT0;
    assign descriptor_valid = command.input_address == DDR_BASE + {40'd0, slot_offset} &&
                              command.output_address == DDR_BASE + {39'd0, output_offset} &&
                              command.input_length != 0 && command.input_length <= 32'd65536 &&
                              command.output_capacity >= 32'h4c0000;
    assign quiesced = !reset && busy == 0 && stage_quiesced;
    assign issue = !reset && !quiesce && !recovery_required && !processing && !busy[slot] && (!force_keyframe || quiesced);
    assign command_ready = issue && stage_ready;
    assign accept = command_valid && command_ready;
    assign release_accepted = !reset && release_valid && output_leases[release_slot] &&
                              release_tag == tags[release_slot];
    assign result_valid = !reset && stage_done;
    assign result.tag = tags[stage_done_slot];
    assign result.output_length = {9'd0, stage_bytes};
    assign result.status = bad_buffer[stage_done_slot] ? BAD_BUFFER :
                           stage_status == 0 ? FRAME_OK : {2'b10, stage_status[5:0]};
    // Each encoded AVC/HEVC PCM picture is an IDR. Input random access is checked by the frame gate.
    assign result.keyframe = stage_status == 0 && stage_bytes != 0;
    // Preserve the full host apertures at 0/4 MiB and 16/21 MiB.
    // The decoder and PCM reader still see each I420 reference as contiguous.
    // Its longest AR is four aligned beats and never crosses a 4 KiB boundary.
    function automatic logic [63:0] surface_address(input logic [32:0] address);
        logic [23:0] offset;
        offset = address[23:0];
        if (address[26])
            return offset[23] ? 64'h2600000 + {41'd0,offset[22:0]} :
                                64'h0800000 + {41'd0,offset[22:0]};
        return 64'h1a00000 + {40'd0,offset};
    endfunction
    assign awaddr = DDR_BASE + (awid == 3 ? {31'd0,stage_awaddr} - DONOR_BASE :
                                           surface_address(stage_awaddr));
    assign araddr = DDR_BASE + (stage_araddr < 33'h103000000 ? {31'd0,stage_araddr} - DONOR_BASE :
                                                              surface_address(stage_araddr));
    assign recovery_required = stage_fault || failed_picture;

    always_ff @(posedge clk) begin
        if (reset) begin
            busy <= 0;
            failed_picture <= 0;
            processing <= 0;
            next_lease <= 1;
        end else begin
            if (stage_done) processing <= 0;
            if (accept) begin
                processing <= 1;
                busy[slot] <= 1;
                tags[slot] <= command.tag;
                bad_buffer[slot] <= !descriptor_valid;
                leases[slot] <= next_lease;
                next_lease <= next_lease == 32'hffff_ffff ? 32'd1 : next_lease + 1'b1;
            end
            if (release_accepted) busy[release_slot] <= 0;
            if (stage_done && stage_status != 0) begin
                busy[stage_done_slot] <= 0;
                // A failed AU may have changed decoder history. Drain accepted
                // work and require coordinated recovery before the next AU.
                if (!bad_buffer[stage_done_slot]) failed_picture <= 1;
            end
        end
    end

    prores_pcm_output_stage stage (
        .clk, .memory_clk, .rst(reset), .memory_ready, .quiesce, .allow_overlap(1'b0), .dual_packet(1'b1),
        .quiesced(stage_quiesced), .memory_idle(), .recovery_required(stage_fault),
        .cmd_valid(command_valid && issue), .cmd_ready(stage_ready), .upload_window_ready(),
        .cmd_bytes(command.input_length[23:0]), .cmd_output_offset(descriptor_valid ? output_offset : 25'd0),
        .cmd_slot(slot), .cmd_lease(next_lease),
        .preload_valid(command_valid && issue && descriptor_valid), .preload_ready(),
        .preload_bytes(command.input_length[23:0]), .preload_lease(next_lease),
        .cancel_valid(1'b0), .cancel_slot(1'b0), .cancel_lease(32'd0),
        .release_valid(release_accepted), .release_slot, .release_lease(leases[release_slot]), .output_leases, .hd_leases(),
        .decode_started(), .decode_slot(), .scale_started(), .scale_slot(), .read_started(), .read_slot(),
        .done_valid(stage_done), .done_ready(1'b1), .done_status(stage_status), .done_bytes(stage_bytes),
        .done_output_offset(), .done_slot(stage_done_slot), .done_lease(),
        .awvalid, .awready, .awaddr(stage_awaddr), .awid, .wvalid, .wready, .wdata, .wstrb,
        .bvalid, .bready, .bresp, .bid, .arvalid, .arready, .araddr(stage_araddr), .arlen, .arid,
        .rvalid, .rready, .rlast, .rresp, .rid, .rdata
    );
endmodule
