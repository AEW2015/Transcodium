// Two independently owned input, HD and output slots for one AVC I_PCM stream.
// The low sequence bit selects the slot. Old output leases survive later
// accepts until a matching release returns from the consumer.
module avc_two_slot_lane #(
    parameter logic [63:0] DDR_BASE = 0
) (
    input logic clk, memory_clk, reset, memory_ready, quiesce,
    output logic quiesced, recovery_required,
    output logic read_started, read_slot,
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
    localparam logic [23:0] SLOT_SIZE = 24'h400000, OUTPUT_OFFSET = 24'hb40000;

    logic [1:0] busy, bad_buffer, output_leases;
    frame_tag_t tags [2];
    logic [31:0] leases [2], next_lease;
    logic [1:0] phase;
    logic accept, issue, slot, release_slot, release_accepted, descriptor_valid;
    logic stage_ready, stage_quiesced, stage_done, stage_done_slot, reset_context;
    logic [7:0] stage_status;
    logic [16:0] stage_bytes;
    logic [23:0] slot_offset, output_offset;
    logic [32:0] stage_awaddr, stage_araddr;

    assign slot = command.tag.sequence_id[0];
    assign release_slot = release_tag.sequence_id[0];
    assign slot_offset = slot ? SLOT_SIZE : 24'd0;
    assign output_offset = OUTPUT_OFFSET + slot_offset;
    assign descriptor_valid = command.input_address == DDR_BASE + {40'd0, slot_offset} &&
                              command.output_address == DDR_BASE + {40'd0, output_offset} &&
                              (command.input_length >= 36 || (command.input_length == 17 && !command.random_access)) &&
                              command.input_length <= 32'h3fff80 &&
                              command.output_capacity >= 65536;
    assign quiesced = !reset && busy == 0 && stage_quiesced;
    assign issue = !reset && !quiesce && !busy[slot] && (!force_keyframe || quiesced);
    assign command_ready = issue && stage_ready;
    assign accept = command_valid && command_ready;
    assign reset_context = accept && force_keyframe && descriptor_valid && phase != 0;
    assign release_accepted = !reset && release_valid && output_leases[release_slot] &&
                              release_tag == tags[release_slot];
    assign result_valid = !reset && stage_done;
    assign result.tag = tags[stage_done_slot];
    assign result.output_length = {15'd0, stage_bytes};
    assign result.status = bad_buffer[stage_done_slot] ? BAD_BUFFER :
                           stage_status == 0 ? FRAME_OK : {2'b10, stage_status[5:0]};
    assign result.keyframe = stage_status == 0 && phase == 0;
    assign awaddr = DDR_BASE + ({31'd0, stage_awaddr} - DONOR_BASE);
    assign araddr = DDR_BASE + ({31'd0, stage_araddr} - DONOR_BASE);

    always_ff @(posedge clk) begin
        if (reset) begin
            busy <= 0;
            phase <= 0;
            next_lease <= 1;
        end else begin
            if (accept) begin
                busy[slot] <= 1;
                tags[slot] <= command.tag;
                bad_buffer[slot] <= !descriptor_valid;
                leases[slot] <= next_lease;
                next_lease <= next_lease == 32'hffff_ffff ? 32'd1 : next_lease + 1'b1;
            end
            if (release_accepted) busy[release_slot] <= 0;
            if (stage_done) begin
                if (stage_status == 0) phase <= phase == 2 ? 0 : phase + 1'b1;
                else busy[stage_done_slot] <= 0;
            end
            if (reset_context) phase <= 0;
        end
    end

    avc_av1_output_stage stage (
        .clk, .memory_clk, .rst(reset), .memory_ready, .quiesce, .allow_overlap(1'b1), .dual_packet(1'b1),
        .quiesced(stage_quiesced), .memory_idle(), .recovery_required, .reset_context,
        .cmd_valid(command_valid && issue), .cmd_ready(stage_ready), .upload_window_ready(),
        .cmd_bytes(command.input_length[23:0]), .cmd_output_offset(descriptor_valid ? output_offset : 24'd0),
        .cmd_slot(slot), .cmd_lease(next_lease),
        .preload_valid(command_valid && issue && descriptor_valid), .preload_ready(),
        .preload_bytes(command.input_length[23:0]), .preload_lease(next_lease),
        .cancel_valid(1'b0), .cancel_slot(1'b0), .cancel_lease(32'd0),
        .release_valid(release_accepted), .release_slot, .release_lease(leases[release_slot]), .output_leases, .hd_leases(),
        .decode_started(), .decode_slot(), .scale_started(), .scale_slot(), .read_started, .read_slot,
        .done_valid(stage_done), .done_ready(1'b1), .done_status(stage_status), .done_bytes(stage_bytes),
        .done_output_offset(), .done_slot(stage_done_slot), .done_lease(),
        .awvalid, .awready, .awaddr(stage_awaddr), .awid, .wvalid, .wready, .wdata, .wstrb,
        .bvalid, .bready, .bresp, .bid, .arvalid, .arready, .araddr(stage_araddr), .arlen, .arid,
        .rvalid, .rready, .rlast, .rresp, .rid, .rdata
    );
endmodule
