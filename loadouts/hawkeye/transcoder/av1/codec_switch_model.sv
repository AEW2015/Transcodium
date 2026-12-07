// Offline harness for the two real codec lanes. The loader models image
// residency and delay while the static controller drains and verifies it.
module codec_switch_model #(
    parameter logic [63:0] DDR_BASE = 0
) (
    input logic clk, memory_clk, reset, memory_ready,
    input logic swap_valid,
    output logic swap_ready,
    input logic [31:0] swap_persona_id,
    input logic memory_idle,
    output logic [31:0] active_persona, active_epoch,
    output logic [3:0] control_state,
    output logic [2:0] control_status,
    output logic isolated,
    input hawkeye_frame_pkg::frame_command_t command,
    input logic command_valid,
    output logic command_ready,
    input logic force_keyframe,
    output hawkeye_frame_pkg::persona_result_t result,
    output logic result_valid,
    input logic release_valid,
    input hawkeye_frame_pkg::frame_tag_t release_tag,
    output logic quiesced, recovery_required,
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

    typedef struct packed {
        logic awvalid, wvalid, bready, arvalid, rready;
        logic [63:0] awaddr, araddr;
        logic [6:0] awid, arid;
        logic [7:0] arlen;
        logic [255:0] wdata;
        logic [31:0] wstrb;
    } ddr_request_t;
    ddr_request_t lane_request [2];
    ddr_request_t request;
    persona_result_t lane_result [2];
    logic [1:0] lane_result_valid, lane_ready, lane_idle, lane_recovery;
    logic [31:0] resident_persona, load_persona_id, loading_persona;
    logic selected, persona_reset, admission_open;
    logic [1:0] random_access_required, random_access_completed;
    logic load_valid, load_ready, load_result_valid, load_result_ready;
    logic [2:0] load_wait;

    assign selected = resident_persona == 2;
    assign command_ready = admission_open && lane_ready[selected];
    assign result_valid = !isolated && lane_result_valid[selected];
    assign result = lane_result[selected];
    assign quiesced = admission_open && lane_idle[selected];
    assign recovery_required = lane_recovery[selected];
    assign random_access_completed = {1'b0, result_valid && result.keyframe && result.status == FRAME_OK};
    assign request = isolated ? '0 : lane_request[selected];
    assign {awvalid, wvalid, bready, arvalid, rready, awaddr, araddr, awid, arid, arlen, wdata, wstrb} = request;

    persona_switch control (
        .clk, .reset_n(!reset), .swap_valid, .swap_ready, .swap_base_id(256'd0), .swap_interface_version(32'd1),
        .swap_persona_id, .swap_image_verified(1'b1), .stream_idle({1'b1, lane_idle[selected]}),
        .memory_idle, .dma_idle(memory_idle), .fences_idle(memory_idle), .admission_open,
        .random_access_completed, .random_access_required, .isolated, .persona_reset, .load_valid,
        .load_ready, .load_persona_id, .load_result_valid, .load_result_ready, .load_succeeded(1'b1),
        .identity_valid(!persona_reset && lane_idle[selected]), .identity_persona_id(resident_persona),
        .completion_generation(result.tag.persona_epoch), .completion_generation_current(),
        .generation(active_epoch), .running_persona_id(active_persona), .control_state, .control_status
    );

    assign load_ready = load_wait == 0 && !load_result_valid;
    always_ff @(posedge clk) begin
        if (reset) begin
            resident_persona <= 1;
            loading_persona <= 1;
            load_wait <= 0;
            load_result_valid <= 0;
        end else if (load_valid && load_ready) begin
            loading_persona <= load_persona_id;
            load_wait <= 3'd5;
        end else if (load_wait != 0) begin
            load_wait <= load_wait - 1'b1;
            if (load_wait == 1) begin
                resident_persona <= loading_persona;
                load_result_valid <= 1;
            end
        end else if (load_result_valid && load_result_ready) begin
            load_result_valid <= 0;
        end
    end

    for (genvar i = 0; i < 2; i++) begin : lanes
        logic lane_reset, enable_lane, admit;
        assign lane_reset = reset || persona_reset || selected != 1'(i);
        assign enable_lane = !isolated && selected == 1'(i);
        assign admit = admission_open && selected == 1'(i) && command_valid;

`define LANE_PORTS \
        .clk, .memory_clk, .reset(lane_reset), .memory_ready, .quiesce(1'b0), \
        .quiesced(lane_idle[i]), .recovery_required(lane_recovery[i]), .command, .command_valid(admit), \
        .command_ready(lane_ready[i]), .force_keyframe(force_keyframe || random_access_required[0]), \
        .result(lane_result[i]), .result_valid(lane_result_valid[i]), .release_valid(release_valid && enable_lane), \
        .release_tag, .awvalid(lane_request[i].awvalid), .awready(awready && enable_lane), \
        .awaddr(lane_request[i].awaddr), .awid(lane_request[i].awid), .wvalid(lane_request[i].wvalid), \
        .wready(wready && enable_lane), .wdata(lane_request[i].wdata), .wstrb(lane_request[i].wstrb), \
        .bvalid(bvalid && enable_lane), .bready(lane_request[i].bready), .bresp, .bid, \
        .arvalid(lane_request[i].arvalid), .arready(arready && enable_lane), .araddr(lane_request[i].araddr), \
        .arlen(lane_request[i].arlen), .arid(lane_request[i].arid), .rvalid(rvalid && enable_lane), \
        .rready(lane_request[i].rready), .rlast, .rresp, .rid, .rdata

        if (i == 0) begin : prores
            prores_av1_persona_lane #(.DDR_BASE(DDR_BASE)) codec (`LANE_PORTS);
        end else begin : hevc
            hevc_av1_persona_lane #(.DDR_BASE(DDR_BASE)) codec (`LANE_PORTS);
        end
`undef LANE_PORTS
    end
endmodule
