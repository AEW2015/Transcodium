module hevc_geometry_persona_lane #(
    parameter logic [63:0] DDR_BASE = 0,
    parameter bit NATIVE_UHD = 0,
    parameter bit INPUT_AVC = 0,
    parameter bit AVC_OVERLAP_BANDS = 0,
    parameter int READ_WINDOW = 1,
    parameter int PIXEL_BYTES = 4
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
    localparam logic [7:0] BAD_PHASE = 8'hed;
    localparam logic [23:0] MaxInputBytes = INPUT_AVC ? 24'h800000 : 24'd65536;
    typedef enum logic [1:0] {IDLE, DECODING, ENCODING, REPORT} phase_t;
    phase_t state;
    logic core_reset, clk_reset, mem_reset, core_valid, core_done_ready, core_release;
    logic [31:0] core_lease;
    logic [23:0] core_input_bytes;
    logic core_ready, core_quiesced, core_done;
    logic [7:0] core_status;
    logic [16:0] core_bytes;

    logic front_ready, front_quiesced, front_recovery, front_done, front_accept, front_release;
    logic [7:0] front_status;
    logic [31:0] front_lease;
    logic [32:0] front_surface;
    logic geom_ready, geom_done, geom_recovery, geom_input_complete, geom_accept;
    logic [7:0] geom_status;
    logic [16:0] geom_bytes;
    logic f_arvalid, f_arready, f_rready, f_awvalid, f_awready, f_wvalid, f_wready, f_bready;
    logic [32:0] f_araddr, f_awaddr;
    logic [7:0] f_arlen;
    logic [6:0] f_arid, f_awid;
    logic [255:0] f_wdata;
    logic [31:0] f_wstrb;
    logic g_arvalid, g_arready, g_rready, g_awvalid, g_awready, g_wvalid, g_wready, g_bready;
    logic [32:0] g_araddr, g_awaddr;
    logic [7:0] g_arlen;
    logic [255:0] g_wdata;
    logic [31:0] g_wstrb;
    logic c_arvalid, c_arready, c_rvalid, c_rlast, c_rready, c_awvalid, c_awready, c_wvalid, c_wready;
    logic c_bvalid, c_bready;
    logic [32:0] c_araddr, c_awaddr;
    logic [7:0] c_arlen;
    logic [1:0] c_rresp, c_bresp;
    logic [6:0] c_rid, c_bid;
    logic [255:0] c_rdata, c_wdata;
    logic [31:0] c_wstrb;

    initial if (INPUT_AVC && NATIVE_UHD)
        $error("The AVC frontend supports native 1440p input");

    altera_reset_synchronizer #(.DEPTH(2), .ASYNC_RESET(1)) reset_codec (
        .clk, .reset_in(core_reset), .reset_out(clk_reset)
    );
    altera_reset_synchronizer #(.DEPTH(2), .ASYNC_RESET(1)) reset_memory (
        .clk(memory_clk), .reset_in(core_reset), .reset_out(mem_reset)
    );

    codec_lane_control #(.INPUT_ADDRESS(DDR_BASE), .OUTPUT_ADDRESS(OUTPUT_ADDRESS),
                         .MAX_INPUT_BYTES(MaxInputBytes)) control (.*);
    assign recovery_required = !reset && (front_recovery || geom_recovery);
    assign core_quiesced = !clk_reset && state == IDLE && front_quiesced && geom_ready && !recovery_required;
    assign core_ready = core_quiesced && front_ready;
    assign core_done = !clk_reset && state == REPORT;
    assign geom_accept = !clk_reset && state == DECODING && front_done &&
                         front_status == 0 && front_lease == core_lease;
    assign front_accept = state == DECODING &&
                          (front_status != 0 || front_lease != core_lease || geom_ready);
    assign front_release = state == ENCODING && geom_done;

    always_ff @(posedge clk) begin
        if (clk_reset) begin
            state <= IDLE;
            core_status <= 0;
            core_bytes <= 0;
        end else begin
            case (state)
                IDLE: if (core_valid && core_ready) state <= DECODING;
                DECODING: if (front_done && front_accept) begin
                    if (geom_accept) state <= ENCODING;
                    else begin
                        core_status <= front_lease == core_lease ? front_status : BAD_PHASE;
                        core_bytes <= 0;
                        state <= REPORT;
                    end
                end
                ENCODING: if (geom_done) begin
                    core_status <= geom_status;
                    core_bytes <= geom_bytes;
                    state <= REPORT;
                end
                REPORT: if (core_done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end

    if (INPUT_AVC) begin : avc
        logic p_arvalid, p_arready, p_rvalid, p_rready, p_rlast;
        logic p_awvalid, p_awready, p_wvalid, p_wready, p_bvalid, p_bready;
        logic [32:0] p_araddr, p_awaddr;
        logic [7:0] p_arlen;
        logic [1:0] p_rresp, p_bresp;
        logic [255:0] p_rdata, p_wdata;
        logic [31:0] p_wstrb;

        assign front_quiesced = front_ready && memory_ready;
        assign front_recovery = 0;
        assign front_lease = core_lease;
        assign f_arid = 0;
        assign f_awid = 0;

        avc_pcm_nv12_packet #(.PACKET_BASE(DONOR_APERTURE),
            .SURFACE0(DONOR_APERTURE + 33'h01001000), .SURFACE1(DONOR_APERTURE + 33'h02001000),
            .WIDTH(2560), .HEIGHT(1440), .PLANAR_I420(1), .OVERLAP_BANDS(AVC_OVERLAP_BANDS)) decode (
            .clk, .rst(clk_reset), .cmd_valid(core_valid && core_ready), .cmd_ready(front_ready),
            .cmd_slot(1'b0), .dual_packet(1'b0), .cmd_bytes(core_input_bytes), .decode_started(),
            .done_valid(front_done), .done_ready(front_accept), .done_status(front_status),
            .surface_valid(), .published_base(front_surface),
            .awvalid(p_awvalid), .awready(p_awready), .awaddr(p_awaddr),
            .wvalid(p_wvalid), .wready(p_wready), .wdata(p_wdata), .wstrb(p_wstrb),
            .bvalid(p_bvalid), .bready(p_bready), .bresp(p_bresp),
            .arvalid(p_arvalid), .arready(p_arready), .araddr(p_araddr), .arlen(p_arlen),
            .rvalid(p_rvalid), .rready(p_rready), .rlast(p_rlast), .rresp(p_rresp), .rdata(p_rdata)
        );
        surface_axi_clock_bridge packet_clock_crossing (
            .codec_clk(clk), .codec_rst(clk_reset), .memory_clk, .memory_rst(mem_reset),
            .c_arvalid(p_arvalid), .c_arready(p_arready), .c_araddr(p_araddr), .c_arlen(p_arlen),
            .c_rvalid(p_rvalid), .c_rlast(p_rlast), .c_rready(p_rready), .c_rresp(p_rresp), .c_rid(), .c_rdata(p_rdata),
            .c_awvalid(p_awvalid), .c_awready(p_awready), .c_awaddr(p_awaddr),
            .c_wvalid(p_wvalid), .c_wready(p_wready), .c_wdata(p_wdata), .c_wstrb(p_wstrb),
            .c_bvalid(p_bvalid), .c_bready(p_bready), .c_bresp(p_bresp), .c_bid(),
            .arvalid(f_arvalid), .arready(f_arready), .araddr(f_araddr), .arlen(f_arlen),
            .rvalid(rvalid && rid == 0), .rready(f_rready), .rlast, .rresp, .rid, .rdata,
            .awvalid(f_awvalid), .awready(f_awready), .awaddr(f_awaddr),
            .wvalid(f_wvalid), .wready(f_wready), .wdata(f_wdata), .wstrb(f_wstrb),
            .bvalid(bvalid && bid == 0), .bready(f_bready), .bresp, .bid
        );
    end else begin : hevc
        hevc_memory_uhd decode (
            .clk, .memory_clk, .rst(core_reset), .memory_ready, .quiesce(1'b0),
            .allow_overlap(1'b0), .dual_packet(1'b0), .quiesced(front_quiesced),
            .recovery_required(front_recovery), .cmd_valid(core_valid && core_ready), .cmd_ready(front_ready),
            .cmd_bytes(core_input_bytes), .cmd_slot(1'b0), .cmd_preloaded(1'b1), .cmd_lease(core_lease),
            .preload_valid(core_valid && core_ready), .preload_ready(), .preload_bytes(core_input_bytes),
            .preload_lease(core_lease), .load_valid(1'b0), .load_ready(), .load_data('0), .load_strb('0), .load_last(1'b0),
            .expire_valid(1'b0), .expire_slot(1'b0), .expire_lease(32'd0),
            .release_valid(front_release), .release_slot(1'b0), .release_lease(core_lease),
            .leases(), .lease0(), .lease1(), .decode_started(), .decode_slot(), .scale_started(), .scale_slot(),
            .done_valid(front_done), .done_ready(front_accept), .done_status(front_status), .done_slot(),
            .done_lease(front_lease), .done_y(front_surface), .done_uv(), .done_pitch(),
            .arvalid(f_arvalid), .arready(f_arready), .araddr(f_araddr), .arlen(f_arlen), .arid(f_arid),
            .rvalid(rvalid && rid < 2), .rready(f_rready), .rlast, .rresp, .rid, .rdata,
            .awvalid(f_awvalid), .awready(f_awready), .awaddr(f_awaddr), .awid(f_awid),
            .wvalid(f_wvalid), .wready(f_wready), .wdata(f_wdata), .wstrb(f_wstrb),
            .bvalid(bvalid && bid < 2), .bready(f_bready), .bresp, .bid
        );
    end
    surface_av1_1440 #(.SCALE_UHD(!NATIVE_UHD && !INPUT_AVC), .NATIVE_UHD(NATIVE_UHD),
                       .READ_WINDOW(READ_WINDOW), .PIXEL_BYTES(PIXEL_BYTES)) surface (
        .clk, .rst(clk_reset), .start_valid(geom_accept), .start_ready(geom_ready),
        .surface_base(front_surface), .output_base(DONOR_APERTURE + {9'd0, OUTPUT_OFFSET}),
        .done_valid(geom_done), .done_ready(state == ENCODING), .done_status(geom_status), .done_bytes(geom_bytes),
        .recovery_required(geom_recovery), .input_complete(geom_input_complete),
        .arvalid(c_arvalid), .arready(c_arready), .araddr(c_araddr), .arlen(c_arlen),
        .rvalid(c_rvalid), .rready(c_rready), .rlast(c_rlast), .rresp(c_rresp), .rid(c_rid), .rdata(c_rdata),
        .awvalid(c_awvalid), .awready(c_awready), .awaddr(c_awaddr),
        .wvalid(c_wvalid), .wready(c_wready), .wdata(c_wdata), .wstrb(c_wstrb),
        .bvalid(c_bvalid), .bready(c_bready), .bresp(c_bresp), .bid(c_bid)
    );
    surface_axi_clock_bridge geometry_clock_crossing (
        .codec_clk(clk), .codec_rst(clk_reset), .memory_clk, .memory_rst(mem_reset),
        .c_arvalid, .c_arready, .c_araddr, .c_arlen, .c_rvalid, .c_rlast, .c_rready, .c_rresp, .c_rid, .c_rdata,
        .c_awvalid, .c_awready, .c_awaddr, .c_wvalid, .c_wready, .c_wdata, .c_wstrb, .c_bvalid, .c_bready, .c_bresp, .c_bid,
        .arvalid(g_arvalid), .arready(g_arready), .araddr(g_araddr), .arlen(g_arlen),
        .rvalid(rvalid && rid == 2), .rready(g_rready), .rlast, .rresp, .rid, .rdata,
        .awvalid(g_awvalid), .awready(g_awready), .awaddr(g_awaddr),
        .wvalid(g_wvalid), .wready(g_wready), .wdata(g_wdata), .wstrb(g_wstrb),
        .bvalid(bvalid && bid == 3), .bready(g_bready), .bresp, .bid
    );

    // The decoder enters its terminal state after both memory clients drain.
    // No new compressed AU can start before the geometry fence releases its
    // raw reference. Keep the two clients' response IDs independent.
    wire geometry_writing = g_awvalid || g_wvalid;
    assign arvalid = !mem_reset && (f_arvalid || g_arvalid);
    assign araddr = DDR_BASE + ({31'd0, g_arvalid ? g_araddr : f_araddr} - {31'd0, DONOR_APERTURE});
    assign arlen = g_arvalid ? g_arlen : f_arlen;
    assign arid = g_arvalid ? 7'd2 : f_arid;
    assign f_arready = !mem_reset && !g_arvalid && arready;
    assign g_arready = !mem_reset && arready;
    assign rready = !mem_reset && (rid == 2 ? g_rready : rid < 2 && f_rready);
    assign awvalid = !mem_reset && (geometry_writing ? g_awvalid : f_awvalid);
    assign wvalid = !mem_reset && (geometry_writing ? g_wvalid : f_wvalid);
    assign awaddr = DDR_BASE + ({31'd0, geometry_writing ? g_awaddr : f_awaddr} - {31'd0, DONOR_APERTURE});
    assign awid = geometry_writing ? 7'd3 : f_awid;
    assign wdata = geometry_writing ? g_wdata : f_wdata;
    assign wstrb = geometry_writing ? g_wstrb : f_wstrb;
    assign {f_awready, f_wready} = !geometry_writing && !mem_reset ? {awready, wready} : 2'b0;
    assign {g_awready, g_wready} = !mem_reset ? {awready, wready} : 2'b0;
    assign bready = !mem_reset && (bid == 3 ? g_bready : bid < 2 && f_bready);
endmodule
