module prores_lane_sim (
    input logic clk, memory_clk, reset,
    input logic command_valid,
    output logic command_ready,
    input logic [31:0] sequence_id, input_length,
    input logic use_wrong_address, force_keyframe,
    input logic release_valid,
    input logic [31:0] release_sequence,
    output logic result_valid, keyframe, quiesced, recovery_required,
    output logic [31:0] result_sequence, output_length,
    output logic [7:0] status,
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
    input logic [6:0] bid,
    output logic arvalid,
    input logic arready,
    output logic [63:0] araddr,
    output logic [7:0] arlen,
    output logic [6:0] arid,
    input logic rvalid,
    output logic rready,
    input logic rlast,
    input logic [6:0] rid,
    input logic [255:0] rdata
`ifdef HAWKEYE_TEST_SWITCH
    , input logic swap_valid,
    output logic swap_ready,
    input logic [31:0] swap_persona_id,
    input logic memory_idle,
    output logic [31:0] active_persona, active_epoch,
    output logic [3:0] control_state,
    output logic [2:0] control_status,
    output logic isolated
`endif
);
    import hawkeye_frame_pkg::*;
    localparam logic [63:0] DDR_BASE = 64'h2000000;
    frame_command_t command;
    frame_tag_t release_tag;
    persona_result_t result;
`ifndef HAWKEYE_TEST_SWITCH
    localparam logic [31:0] active_epoch = 1;
`endif

    assign command = {
        active_epoch, 32'd2, sequence_id, 32'd3, 32'd4,
        use_wrong_address ? DDR_BASE + 64'd32 : DDR_BASE, DDR_BASE + 64'hb40000,
        input_length, 32'd65536, 64'd0, 64'd0, 1'b1, 1'b0
    };
    assign release_tag = {active_epoch, 32'd2, release_sequence};
    assign {result_sequence, output_length, status, keyframe} = {
        result.tag.sequence_id, result.output_length, result.status, result.keyframe
    };

`ifdef HAWKEYE_TEST_SWITCH
    codec_switch_model #(.DDR_BASE(DDR_BASE)) lane (
        .swap_valid, .swap_ready, .swap_persona_id, .memory_idle, .active_persona, .active_epoch,
        .control_state, .control_status, .isolated,
`elsif HAWKEYE_TEST_HEVC
    hevc_av1_persona_lane #(.DDR_BASE(DDR_BASE)) lane (
        .quiesce(1'b0),
`else
    prores_av1_persona_lane #(.DDR_BASE(DDR_BASE)) lane (
        .quiesce(1'b0),
`endif
        .clk, .memory_clk, .reset, .memory_ready(1'b1), .quiesced, .recovery_required,
        .command, .command_valid, .command_ready, .force_keyframe, .result, .result_valid,
        .release_valid, .release_tag, .awvalid, .awready, .awaddr, .awid, .wvalid, .wready, .wdata, .wstrb,
        .bvalid, .bready, .bresp(2'd0), .bid, .arvalid, .arready, .araddr, .arlen, .arid,
        .rvalid, .rready, .rlast, .rresp(2'd0), .rid, .rdata
    );
endmodule
