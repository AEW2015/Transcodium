// Publish a complete native UHD NV12 surface only after all writer B responses
// and packet reads drain. A matching downstream release returns slot ownership.
// A producer may preload a compressed packet only after its ingress B drain.
module prores_uhd_lease #(
    parameter logic [32:0] DDR_BASE = 33'h100000000,
    parameter bit PLANAR = 1'b0,
    parameter logic [32:0] RAW0_OFFSET = 0,
    parameter logic [32:0] RAW1_OFFSET = 33'h01000000,
    parameter logic [32:0] PACKET_OFFSET = 33'h02000000
) (
    input logic clk, memory_clk, rst, memory_ready, quiesce,
    output logic quiesced, recovery_required,
    input logic cmd_valid,
    output logic cmd_ready,
    input logic [23:0] cmd_bytes,
    input logic cmd_slot, cmd_preloaded,
    input logic [31:0] cmd_lease,
    input logic preload_valid,
    output logic preload_ready,
    input logic [23:0] preload_bytes,
    input logic [31:0] preload_lease,
    input logic load_valid,
    output logic load_ready,
    input logic [255:0] load_data,
    input logic [31:0] load_strb,
    input logic load_last,
    input logic expire_valid, expire_slot,
    input logic [31:0] expire_lease,
    input logic release_valid, release_slot,
    input logic [31:0] release_lease,
    output logic [1:0] leases,
    output logic [31:0] lease0, lease1,
    output logic decode_started,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic done_slot,
    output logic [31:0] done_lease,
    output logic [32:0] done_y, done_uv,
    output logic [31:0] done_pitch, done_chroma_pitch,
    output logic awvalid, wvalid, bready,
    input logic awready, wready, bvalid,
    output logic [32:0] awaddr,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic [1:0] bresp,
    input logic [6:0] bid,
    output logic arvalid, rready,
    input logic arready, rvalid, rlast,
    output logic [32:0] araddr,
    input logic [1:0] rresp,
    input logic [6:0] rid,
    input logic [255:0] rdata
);
    localparam logic [32:0] UHD0 = DDR_BASE + RAW0_OFFSET, UHD1 = DDR_BASE + RAW1_OFFSET;
    localparam logic [32:0] PACKET_BASE = DDR_BASE + PACKET_OFFSET;
    localparam logic [32:0] UHD_UV = 33'd8294400;
    localparam logic [7:0] EXPIRED = 8'hec, WRONG_LEASE = 8'hed, INVALID_PRELOAD = 8'hee,
                           MEMORY_ERROR = 8'hef;
    typedef enum logic [1:0] {IDLE, PACKET, REPORT, HALTED} state_t;
    state_t state;
    logic codec_rst, memory_rst, ready_memory_qualified, ready_codec;
    logic packet_ready, packet_done, packet_surface;
    logic accept, valid_lease, valid_preload, expire_match, expired, calibration_lost;
    logic [7:0] packet_status;
    logic [32:0] packet_base;
    logic [31:0] epochs [2];
    logic [7:0] arlen_unused;

    typedef struct packed {
        logic arvalid, rready, awvalid, wvalid, bready;
        logic [32:0] araddr, awaddr;
        logic [255:0] wdata;
        logic [31:0] wstrb;
    } request_t;
    typedef struct packed {
        logic arready, rvalid, rlast, awready, wready, bvalid;
        logic [1:0] rresp, bresp;
        logic [6:0] rid, bid;
        logic [255:0] rdata;
    } response_t;
    request_t c;
    response_t m;

    initial begin
        if ((DDR_BASE[4:0] | RAW0_OFFSET[4:0] | RAW1_OFFSET[4:0] | PACKET_OFFSET[4:0]) != 0 ||
            {1'b0, DDR_BASE} + {1'b0, RAW0_OFFSET} + 34'd12441600 > (34'd1 << 33) ||
            {1'b0, DDR_BASE} + {1'b0, RAW1_OFFSET} + 34'd12441600 > (34'd1 << 33) ||
            {1'b0, DDR_BASE} + {1'b0, PACKET_OFFSET} + 34'h00800000 > (34'd1 << 33))
            $error("UHD surfaces and compressed scratch must fit inside the aligned 33-bit DDR aperture");
    end

    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_codec(.clk,.reset_in(rst),.reset_out(codec_rst));
    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_memory(.clk(memory_clk),.reset_in(rst),.reset_out(memory_rst));
    always_ff @(posedge memory_clk) ready_memory_qualified <= memory_ready && !memory_rst;
    altera_std_synchronizer_nocut #(.depth(3)) cal_sync (
        .clk,.reset_n(!codec_rst),.din(ready_memory_qualified),.dout(ready_codec));

    assign valid_lease = cmd_lease > epochs[cmd_slot];
    assign valid_preload = !cmd_preloaded || (preload_valid && preload_lease == cmd_lease && preload_bytes == cmd_bytes);
    assign cmd_ready = !codec_rst && !quiesce && ready_codec && state == IDLE && packet_ready && !leases[cmd_slot];
    assign accept = cmd_valid && cmd_ready;
    assign preload_ready = accept && valid_lease && valid_preload && cmd_preloaded && cmd_bytes >= 36 && cmd_bytes <= 24'h800000;
    assign quiesced = !codec_rst && state == IDLE && leases == 0;
    assign expire_match = expire_valid && expire_slot == done_slot && expire_lease == done_lease && state == PACKET;
    assign done_valid = !codec_rst && state == REPORT;
    assign lease0 = epochs[0];
    assign lease1 = epochs[1];
    assign done_y = done_slot ? UHD1 : UHD0;
    assign done_uv = done_y + UHD_UV;
    assign done_pitch = 32'd3840;
    assign done_chroma_pitch = PLANAR ? 32'd1920 : 32'd3840;
    assign recovery_required = !codec_rst && (state == HALTED || calibration_lost);

    always_ff @(posedge clk) begin
        if (codec_rst) begin
            state <= IDLE;
            leases <= 0;
            epochs[0] <= 0;
            epochs[1] <= 0;
            expired <= 0;
            calibration_lost <= 0;
        end else begin
            if (release_valid && leases[release_slot] && release_lease == epochs[release_slot] &&
                !(state == REPORT && release_slot == done_slot && !done_ready))
                leases[release_slot] <= 0;
            if (expire_match) expired <= 1;
            if (state == PACKET && !ready_codec) calibration_lost <= 1;
            case (state)
                IDLE: if (accept) begin
                    done_slot <= cmd_slot;
                    done_lease <= cmd_lease;
                    expired <= 0;
                    if (!valid_lease) begin
                        done_status <= WRONG_LEASE;
                        state <= REPORT;
                    end else if (!valid_preload) begin
                        done_status <= INVALID_PRELOAD;
                        state <= REPORT;
                    end else begin
                        epochs[cmd_slot] <= cmd_lease;
                        state <= PACKET;
                    end
                end
                PACKET: if (packet_done) begin
                    if (calibration_lost || !ready_codec) done_status <= MEMORY_ERROR;
                    else if (expired || expire_match) done_status <= EXPIRED;
                    else if (!packet_surface) done_status <= packet_status;
                    else if (packet_base != done_y) done_status <= WRONG_LEASE;
                    else begin
                        leases[done_slot] <= 1;
                        done_status <= 0;
                    end
                    state <= REPORT;
                end
                REPORT: if (done_ready) state <= recovery_required ? HALTED : IDLE;
                default: ;
            endcase
        end
    end

    prores_packet_ddr #(.PACKET_BASE(PACKET_BASE),.SURFACE0(UHD0),.SURFACE1(UHD1),.PLANAR(PLANAR)) packet (
        .clk,.rst(codec_rst),.quiesce(1'b0),.quiesced(),
        .cancel_load(expired || expire_match || calibration_lost || !ready_codec),
        .cmd_valid(accept && valid_lease && valid_preload),.cmd_ready(packet_ready),.cmd_bytes,.cmd_slot,.cmd_preloaded,
        .load_valid,.load_ready,.load_data,.load_strb,.load_last,.decode_started,
        .done_valid(packet_done),.done_ready(state == PACKET),.done_status(packet_status),
        .surface_valid(packet_surface),.published_base(packet_base),
        .awvalid(c.awvalid),.awready(m.awready),.awaddr(c.awaddr),
        .wvalid(c.wvalid),.wready(m.wready),.wdata(c.wdata),.wstrb(c.wstrb),
        .bvalid(m.bvalid),.bready(c.bready),.bresp(m.bresp),.bid(m.bid),
        .arvalid(c.arvalid),.arready(m.arready),.araddr(c.araddr),
        .rvalid(m.rvalid),.rready(c.rready),.rlast(m.rlast),.rresp(m.rresp),.rid(m.rid),.rdata(m.rdata)
    );
    surface_axi_clock_bridge bridge (
        .codec_clk(clk),.codec_rst,.memory_clk,.memory_rst,
        .c_arvalid(c.arvalid),.c_arready(m.arready),.c_araddr(c.araddr),.c_arlen(8'd0),
        .c_rvalid(m.rvalid),.c_rlast(m.rlast),.c_rready(c.rready),.c_rresp(m.rresp),.c_rid(m.rid),.c_rdata(m.rdata),
        .c_awvalid(c.awvalid),.c_awready(m.awready),.c_awaddr(c.awaddr),
        .c_wvalid(c.wvalid),.c_wready(m.wready),.c_wdata(c.wdata),.c_wstrb(c.wstrb),
        .c_bvalid(m.bvalid),.c_bready(c.bready),.c_bresp(m.bresp),.c_bid(m.bid),
        .arvalid,.arready,.araddr,.arlen(arlen_unused),.rvalid,.rlast,.rready,.rresp,.rid,.rdata,
        .awvalid,.awready,.awaddr,.wvalid,.wready,.wdata,.wstrb,.bvalid,.bready,.bresp,.bid
    );
endmodule
