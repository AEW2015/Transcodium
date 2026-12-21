module hevc_pcm_persona_lane #(
    parameter logic [63:0] DDR_BASE = 0
) (
    input  logic clk,
    input  logic memory_clk,
    input  logic reset,
    input  logic memory_ready,
    input  logic quiesce,
    output logic quiesced,
    output logic recovery_required,

    input  hawkeye_frame_pkg::frame_command_t command,
    input  logic command_valid,
    output logic command_ready,
    input  logic force_keyframe,
    output hawkeye_frame_pkg::persona_result_t result,
    output logic result_valid,
    input  logic release_valid,
    input  hawkeye_frame_pkg::frame_tag_t release_tag,

    output logic awvalid,
    input  logic awready,
    output logic [63:0] awaddr,
    output logic [6:0] awid,
    output logic wvalid,
    input  logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input  logic bvalid,
    output logic bready,
    input  logic [1:0] bresp,
    input  logic [6:0] bid,
    output logic arvalid,
    input  logic arready,
    output logic [63:0] araddr,
    output logic [7:0] arlen,
    output logic [6:0] arid,
    input  logic rvalid,
    output logic rready,
    input  logic rlast,
    input  logic [1:0] rresp,
    input  logic [6:0] rid,
    input  logic [255:0] rdata
);
    localparam logic [32:0] DONOR_APERTURE = 33'h102000000;
    localparam logic [23:0] OUTPUT_OFFSET = 24'hb40000;
    localparam logic [63:0] OUTPUT_ADDRESS = DDR_BASE + {40'd0, OUTPUT_OFFSET};

    logic core_reset, core_valid, core_done_ready, core_release;
    logic [31:0] core_lease;
    logic [23:0] core_input_bytes;
    logic core_ready, core_quiesced, core_recovery, core_done;
    logic [7:0] core_status;
    logic [22:0] core_bytes;
    logic [32:0] core_awaddr, core_araddr;

    assign recovery_required = !reset && core_recovery;
    assign awaddr = DDR_BASE + ({31'd0, core_awaddr} - {31'd0, DONOR_APERTURE});
    assign araddr = DDR_BASE + ({31'd0, core_araddr} - {31'd0, DONOR_APERTURE});

    pcm_codec_lane_control #(.INPUT_ADDRESS(DDR_BASE), .OUTPUT_ADDRESS(OUTPUT_ADDRESS),
                         .MAX_INPUT_BYTES(24'd65536)) control (.*);

    if (DDR_BASE == 0) begin : first_au_command
        p8_first_au_tag p8_command (
            .clk, .rst(reset), .command_take(command_valid && command_ready), .terminal(result_valid), .command, .result
        );
    end

    // The donor engine uses one preloaded compressed window and owns the
    // decoded HD and encoded output windows until their respective fences.
    prores_pcm_output_stage core (
        .clk, .memory_clk, .rst(core_reset), .memory_ready,
        .quiesce(1'b0), .allow_overlap(1'b0), .dual_packet(1'b0),
        .quiesced(core_quiesced), .memory_idle(), .recovery_required(core_recovery),
        .cmd_valid(core_valid), .cmd_ready(core_ready), .upload_window_ready(),
        .cmd_bytes(core_input_bytes), .cmd_output_offset(OUTPUT_OFFSET), .cmd_slot(1'b0), .cmd_lease(core_lease),
        .preload_valid(core_valid), .preload_ready(), .preload_bytes(core_input_bytes), .preload_lease(core_lease),
        .cancel_valid(1'b0), .cancel_slot(1'b0), .cancel_lease(32'd0),
        .release_valid(core_release), .release_slot(1'b0), .release_lease(core_lease), .output_leases(), .hd_leases(),
        .decode_started(), .decode_slot(), .scale_started(), .scale_slot(), .read_started(), .read_slot(),
        .done_valid(core_done), .done_ready(core_done_ready), .done_status(core_status),
        .done_bytes(core_bytes), .done_output_offset(), .done_slot(), .done_lease(),
        .awvalid, .awready, .awaddr(core_awaddr), .awid, .wvalid, .wready, .wdata, .wstrb,
        .bvalid, .bready, .bresp, .bid,
        .arvalid, .arready, .araddr(core_araddr), .arlen, .arid, .rvalid, .rready, .rlast, .rresp, .rid, .rdata
    );
endmodule
