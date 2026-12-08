// P1 q120 encoder for leased 1080p NV12 scaler surfaces.
module prores_memory_av1_shared (
    input logic clk, memory_clk, rst, memory_ready, quiesce, allow_overlap, dual_packet,
    output logic quiesced, recovery_required,
    av1_encoder_link.lane encoder_link,
    output logic context_owned,
    input logic cmd_valid,
    output logic cmd_ready,
    input logic [23:0] cmd_bytes,
    input logic cmd_slot,
    input logic [31:0] cmd_lease,
    input logic preload_valid,
    output logic preload_ready,
    input logic [23:0] preload_bytes,
    input logic [31:0] preload_lease,
    input logic expire_valid, expire_slot,
    input logic [31:0] expire_lease,
    output logic [1:0] leases,
    output logic decode_started, decode_slot, scale_started, scale_slot, read_started, read_slot,
    output logic lease_released, released_slot,
    output logic observed_pixel_valid,
    output logic [15:0] observed_pixel,
    output logic byte_valid, byte_last,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic done_slot,
    output logic [31:0] done_lease,
    output logic awvalid, wvalid, bready,
    input logic awready, wready, bvalid,
    output logic [32:0] awaddr,
    output logic [6:0] awid,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic [1:0] bresp,
    input logic [6:0] bid,
    output logic arvalid, rready,
    input logic arready, rvalid, rlast,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    output logic [6:0] arid,
    input logic [1:0] rresp,
    input logic [6:0] rid,
    input logic [255:0] rdata
);
    localparam logic [32:0] HD0 = 33'h102800000, HD1 = 33'h102c00000, UV_OFFSET = 33'd2073600;
    localparam logic [31:0] HD_PITCH = 32'd1920;
    localparam logic [7:0] BAD_ENCODER = 8'he9, BAD_LEASE = 8'hea;
    typedef enum logic [1:0] {IDLE, ACTIVE, REPORT} state_t;
    state_t state;
    logic codec_rst, memory_rst, source_quiesced, source_recovery;
    logic source_done, source_ready, source_slot, source_lease_matches;
    logic [31:0] source_lease, source_pitch, lease0, lease1;
    logic [32:0] source_y, source_uv;
    logic [7:0] source_status;
    logic packet_offer, packet_ready, packet_valid, packet_last, packet_done, packet_error;
    logic packet_done_slot, packet_done_matches, output_closed, active_lease_matches;
    logic [31:0] packet_done_lease;
    logic [7:0] packet_byte;
    logic fault, active_fault, release_now;
    logic c_arvalid, c_arready, c_rvalid, c_rready, c_rlast;
    logic [32:0] c_araddr;
    logic [7:0] c_arlen;
    logic [6:0] c_rid;
    logic [1:0] c_rresp;
    logic [255:0] c_rdata;
    logic p_arvalid, p_arready, p_rready, h_arvalid, h_arready, h_rready;
    logic [32:0] p_araddr, h_araddr;
    logic [7:0] p_arlen, h_arlen;
    logic [6:0] p_arid;
    logic ar_locked, ar_grant, ar_priority, reader_owner, port_fault, fault_codec;

    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_codec(.clk,.reset_in(rst),.reset_out(codec_rst));
    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_memory(.clk(memory_clk),.reset_in(rst),.reset_out(memory_rst));
    altera_std_synchronizer_nocut #(.depth(3)) read_id_sync (
        .clk,.reset_n(!codec_rst),.din(port_fault),.dout(fault_codec));

    assign source_lease_matches = source_lease != 0 && leases[source_slot] &&
                                  source_lease == (source_slot ? lease1 : lease0) &&
                                  source_y == (source_slot ? HD1 : HD0) &&
                                  source_uv == (source_slot ? HD1 + UV_OFFSET : HD0 + UV_OFFSET) &&
                                  source_pitch == HD_PITCH;
    assign active_lease_matches = leases[done_slot] && done_lease == (done_slot ? lease1 : lease0);
    assign packet_offer = !codec_rst && state == IDLE && !recovery_required &&
                          source_done && source_status == 0 && source_lease_matches;
    assign source_ready = !codec_rst && state == IDLE && !fault &&
                          (source_status != 0 || !source_lease_matches || recovery_required || packet_ready);
    assign packet_done_matches = packet_done_slot == done_slot && packet_done_lease == done_lease;
    assign active_fault = packet_error || source_recovery || fault_codec || !active_lease_matches ||
                          (packet_done && (!packet_done_matches || !output_closed));
    assign release_now = !codec_rst && state == ACTIVE && packet_done && !active_fault;
    assign lease_released = release_now;
    assign released_slot = done_slot;
    assign done_valid = !codec_rst && state == REPORT;
    assign recovery_required = !codec_rst && (source_recovery || fault || fault_codec);
    assign quiesced = !codec_rst && source_quiesced && state == IDLE && !recovery_required;
    assign byte_valid = !codec_rst && state == ACTIVE && !active_fault && packet_valid;
    assign byte_last = byte_valid && packet_last;
    assign byte_data = packet_byte;

    // Every frame initializes its own AV1 contexts in the two tile encoders.
    assign context_owned = 1'b0;
    assign encoder_link.request = 1'b0;
    assign encoder_link.pixel_valid = 1'b0;
    assign encoder_link.pixels = '0;
    assign encoder_link.byte_ready = 1'b0;
    assign encoder_link.abort_frame = 1'b0;
    assign encoder_link.publish = 1'b0;
    assign encoder_link.publish_ok = 1'b0;
    assign encoder_link.reset_context = 1'b0;
    assign observed_pixel_valid = 1'b0;
    assign observed_pixel = '0;

    always_ff @(posedge clk) begin
        if (codec_rst) begin
            state <= IDLE;
            fault <= 1'b0;
            output_closed <= 1'b0;
        end else case (state)
            IDLE: if (source_done && source_ready) begin
                done_slot <= source_slot;
                done_lease <= source_lease;
                output_closed <= 1'b0;
                if (source_status != 0 || !source_lease_matches || recovery_required) begin
                    done_status <= source_status != 0 ? source_status :
                                   !source_lease_matches ? BAD_LEASE : BAD_ENCODER;
                    fault <= source_status == 0;
                    state <= REPORT;
                end else begin
                    state <= ACTIVE;
                end
            end
            ACTIVE: begin
                if (byte_valid && byte_ready && byte_last) output_closed <= 1'b1;
                if (active_fault) begin
                    // Keep this surface quarantined. The bridge retires issued
                    // transactions without flushing a single clock domain.
                    fault <= 1'b1;
                    done_status <= !active_lease_matches || (packet_done && !packet_done_matches) ?
                                   BAD_LEASE : BAD_ENCODER;
                    state <= REPORT;
                end else if (release_now) begin
                    done_status <= 0;
                    state <= REPORT;
                end
            end
            REPORT: if (done_ready) state <= IDLE;
            default: state <= IDLE;
        endcase
    end

    prores_memory_scale source (
        .clk,.memory_clk,.rst,.memory_ready,.quiesce,.allow_overlap,.dual_packet,
        .quiesced(source_quiesced),.recovery_required(source_recovery),
        .cmd_valid,.cmd_ready,.cmd_bytes,.cmd_slot,.cmd_preloaded(1'b1),.cmd_lease,
        .preload_valid,.preload_ready,.preload_bytes,.preload_lease,
        .load_valid(1'b0),.load_ready(),.load_data(256'd0),.load_strb(32'd0),.load_last(1'b0),
        .expire_valid,.expire_slot,.expire_lease,.release_valid(release_now),.release_slot(done_slot),.release_lease(done_lease),
        .leases,.lease0,.lease1,.decode_started,.decode_slot,.scale_started,.scale_slot,
        .done_valid(source_done),.done_ready(source_ready),.done_status(source_status),.done_slot(source_slot),
        .done_lease(source_lease),.done_y(source_y),.done_uv(source_uv),.done_pitch(source_pitch),
        .awvalid,.wvalid,.bready,.awready,.wready,.bvalid,.awaddr,.awid,.wdata,.wstrb,.bresp,.bid,
        .arvalid(p_arvalid),.rready(p_rready),.arready(p_arready),.rvalid(rvalid && rid < 2),.rlast,
        .araddr(p_araddr),.arlen(p_arlen),.arid(p_arid),.rresp,.rid,.rdata
    );

    av1_camera_stripe_packet #(.FRAME_CAPACITY(65521)) stripe_encoder (
        .clk,.rst(codec_rst),.abort_frame(fault || source_recovery || fault_codec),
        .frame_start_valid(packet_offer),.frame_start_ready(packet_ready),
        .surface_slot(source_slot),.surface_lease(source_lease),.surface_y(source_y),.surface_uv(source_uv),
        .order_hint(7'd0),.disable_frame_end_update_cdf(1'b0),.context_update_tile_id(1'b0),
        .loop_filter_sharpness(3'd0),.loop_filter_delta_enabled(1'b1),
        .arvalid(c_arvalid),.arready(c_arready),.araddr(c_araddr),.arlen(c_arlen),.arid(),
        .rvalid(c_rvalid),.rready(c_rready),.rdata(c_rdata),.rid(c_rid),.rresp(c_rresp),.rlast(c_rlast),
        .out_valid(packet_valid),.out_ready(state == ACTIVE && !active_fault && byte_ready),
        .out_byte(packet_byte),.out_last(packet_last),.frame_done_valid(packet_done),
        .frame_done_ready(release_now),.frame_done_slot(packet_done_slot),.frame_done_lease(packet_done_lease),
        .frame_error(packet_error)
    );
    surface_axi_clock_bridge stripe_crossing (
        .codec_clk(clk),.codec_rst,.memory_clk,.memory_rst,.c_arvalid,.c_arready,.c_araddr,.c_arlen,
        .c_rvalid,.c_rlast,.c_rready,.c_rresp,.c_rid,.c_rdata,
        .c_awvalid(1'b0),.c_awready(),.c_awaddr(33'd0),.c_wvalid(1'b0),.c_wready(),.c_wdata(256'd0),.c_wstrb(32'd0),
        .c_bvalid(),.c_bready(1'b1),.c_bresp(),.c_bid(),
        .arvalid(h_arvalid),.arready(h_arready),.araddr(h_araddr),.arlen(h_arlen),
        .rvalid(rvalid && rid == 2),.rlast,.rready(h_rready),.rresp,.rid,.rdata,
        .awvalid(),.awready(1'b0),.awaddr(),.wvalid(),.wready(1'b0),.wdata(),.wstrb(),
        .bvalid(1'b0),.bready(),.bresp(2'd0),.bid(7'd0)
    );

    // The first stripe starts with one read at the exact HD luma base.
    assign read_started = h_arvalid && h_arready && (h_araddr == HD0 || h_araddr == HD1);
    assign read_slot = h_araddr == HD1;

    // Preserve AR grants while stalled. ID 2 belongs to the stripe reader,
    // while the scaler and packet decode paths keep their existing IDs 0/1.
    assign reader_owner = ar_locked ? ar_grant : h_arvalid && (!p_arvalid || ar_priority);
    assign arvalid = !memory_rst && (reader_owner ? h_arvalid : p_arvalid);
    assign araddr = reader_owner ? h_araddr : p_araddr;
    assign arlen = reader_owner ? h_arlen : p_arlen;
    assign arid = reader_owner ? 7'd2 : p_arid;
    assign h_arready = !memory_rst && reader_owner && arready;
    assign p_arready = !memory_rst && !reader_owner && arready;
    assign rready = !memory_rst && (rid == 2 ? h_rready : rid < 2 && p_rready);
    always_ff @(posedge memory_clk) begin
        if (memory_rst) begin
            ar_locked <= 1'b0;
            ar_priority <= 1'b0;
            port_fault <= 1'b0;
        end else begin
            if (rvalid && rid > 2) port_fault <= 1'b1;
            if (arvalid && arready) begin
                ar_priority <= !reader_owner;
                ar_locked <= 1'b0;
            end else if (arvalid) begin
                ar_locked <= 1'b1;
                ar_grant <= reader_owner;
            end
        end
    end
endmodule
