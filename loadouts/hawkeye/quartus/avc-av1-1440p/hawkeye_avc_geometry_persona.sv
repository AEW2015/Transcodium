module hawkeye_avc_geometry_persona (
    input wire clk_125m,
    input wire persona_reset,
    input wire persona_quiesce,
    output wire [1:0] persona_idle,
    output wire [1:0] recovery_required,
    input wire [1:0][$bits(hawkeye_frame_pkg::frame_command_t)-1:0] persona_command,
    input wire [1:0] persona_command_valid,
    output wire [1:0] persona_command_ready,
    input wire [1:0] force_keyframe,
    output wire [1:0][$bits(hawkeye_frame_pkg::persona_result_t)-1:0] persona_result,
    output wire [1:0] persona_result_valid,
    input wire [1:0] persona_release_valid,
    input wire [1:0][$bits(hawkeye_frame_pkg::frame_tag_t)-1:0] persona_release_tag,
    output logic identity_valid,
    output logic [31:0] identity_persona_id,
    input wire a_memory_clk,
    input wire a_memory_ready,
    output wire slot_a_awvalid,
    input wire slot_a_awready,
    output wire [63:0] slot_a_awaddr,
    output wire [6:0] slot_a_awid,
    output wire slot_a_wvalid,
    input wire slot_a_wready,
    output wire [255:0] slot_a_wdata,
    output wire [31:0] slot_a_wstrb,
    input wire slot_a_bvalid,
    output wire slot_a_bready,
    input wire [1:0] slot_a_bresp,
    input wire [6:0] slot_a_bid,
    output wire slot_a_arvalid,
    input wire slot_a_arready,
    output wire [63:0] slot_a_araddr,
    output wire [7:0] slot_a_arlen,
    output wire [6:0] slot_a_arid,
    input wire slot_a_rvalid,
    output wire slot_a_rready,
    input wire slot_a_rlast,
    input wire [1:0] slot_a_rresp,
    input wire [6:0] slot_a_rid,
    input wire [255:0] slot_a_rdata,
    input wire b_memory_clk,
    input wire b_memory_ready,
    output wire slot_b_awvalid,
    input wire slot_b_awready,
    output wire [63:0] slot_b_awaddr,
    output wire [6:0] slot_b_awid,
    output wire slot_b_wvalid,
    input wire slot_b_wready,
    output wire [255:0] slot_b_wdata,
    output wire [31:0] slot_b_wstrb,
    input wire slot_b_bvalid,
    output wire slot_b_bready,
    input wire [1:0] slot_b_bresp,
    input wire [6:0] slot_b_bid,
    output wire slot_b_arvalid,
    input wire slot_b_arready,
    output wire [63:0] slot_b_araddr,
    output wire [7:0] slot_b_arlen,
    output wire [6:0] slot_b_arid,
    input wire slot_b_rvalid,
    output wire slot_b_rready,
    input wire slot_b_rlast,
    input wire [1:0] slot_b_rresp,
    input wire [6:0] slot_b_rid,
    input wire [255:0] slot_b_rdata
);
    always_ff @(posedge clk_125m) begin
        identity_valid <= !persona_reset;
        identity_persona_id <= persona_reset ? 32'd0 : 32'd12;
    end
    hevc_geometry_persona_lane #(.DDR_BASE(64'h0000000000000000), .NATIVE_UHD(1'b0), .INPUT_AVC(1'b1), .AVC_OVERLAP_BANDS(1'b1), .READ_WINDOW(4)) persona_a (
        .clk(clk_125m),
        .memory_clk(a_memory_clk),
        .reset(persona_reset),
        .memory_ready(a_memory_ready),
        .quiesce(persona_quiesce),
        .quiesced(persona_idle[0]),
        .recovery_required(recovery_required[0]),
        .command(persona_command[0]),
        .command_valid(persona_command_valid[0]),
        .command_ready(persona_command_ready[0]),
        .force_keyframe(force_keyframe[0]),
        .result(persona_result[0]),
        .result_valid(persona_result_valid[0]),
        .release_valid(persona_release_valid[0]),
        .release_tag(persona_release_tag[0]),
        .awvalid(slot_a_awvalid),
        .awready(slot_a_awready),
        .awaddr(slot_a_awaddr),
        .awid(slot_a_awid),
        .wvalid(slot_a_wvalid),
        .wready(slot_a_wready),
        .wdata(slot_a_wdata),
        .wstrb(slot_a_wstrb),
        .bvalid(slot_a_bvalid),
        .bready(slot_a_bready),
        .bresp(slot_a_bresp),
        .bid(slot_a_bid),
        .arvalid(slot_a_arvalid),
        .arready(slot_a_arready),
        .araddr(slot_a_araddr),
        .arlen(slot_a_arlen),
        .arid(slot_a_arid),
        .rvalid(slot_a_rvalid),
        .rready(slot_a_rready),
        .rlast(slot_a_rlast),
        .rresp(slot_a_rresp),
        .rid(slot_a_rid),
        .rdata(slot_a_rdata)
    );
    assign slot_b_araddr = '0;
    assign slot_b_arid = '0;
    assign slot_b_arlen = '0;
    assign slot_b_arvalid = '0;
    assign slot_b_awaddr = '0;
    assign slot_b_awid = '0;
    assign slot_b_awvalid = '0;
    assign slot_b_bready = '0;
    assign slot_b_rready = '0;
    assign slot_b_wdata = '0;
    assign slot_b_wstrb = '0;
    assign slot_b_wvalid = '0;
    assign persona_idle[1] = 1'b1;
    assign persona_command_ready[1] = 1'b0;
    assign persona_result_valid[1] = 1'b0;
    assign persona_result[1] = '0;
    assign recovery_required[1] = 1'b0;
endmodule
