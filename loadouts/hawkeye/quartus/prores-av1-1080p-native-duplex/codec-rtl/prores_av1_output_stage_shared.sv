// Ordered descriptor and AV1 DDR output leases. The two output windows lie
// above their reserved pitched HD surfaces and beyond the 8 MiB packet slot.
module prores_av1_output_stage_shared (
    input logic clk, memory_clk, rst, memory_ready, quiesce, allow_overlap, dual_packet,
    output logic quiesced, memory_idle, recovery_required,
    av1_encoder_link.lane encoder_link,
    input logic reset_context,
    input logic cmd_valid,
    output logic cmd_ready, upload_window_ready,
    input logic [23:0] cmd_bytes, cmd_output_offset,
    input logic cmd_slot,
    input logic [31:0] cmd_lease,
    input logic preload_valid,
    output logic preload_ready,
    input logic [23:0] preload_bytes,
    input logic [31:0] preload_lease,
    input logic cancel_valid, cancel_slot,
    input logic [31:0] cancel_lease,
    input logic release_valid, release_slot,
    input logic [31:0] release_lease,
    output logic [1:0] output_leases, hd_leases,
    output logic decode_started, decode_slot, scale_started, scale_slot, read_started, read_slot,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic [16:0] done_bytes,
    output logic [23:0] done_output_offset,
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
    localparam logic [32:0] APERTURE=33'h102000000;
    localparam logic [23:0] OUTPUT0=24'hb40000, OUTPUT1=24'hf40000;
    localparam logic [24:0] LIMIT0=25'h0c00000, LIMIT1=25'h1000000;
    localparam logic [7:0] BAD_RANGE=8'he0, CANCELED=8'he3, BAD_CONTEXT=8'he5;
    logic codec_rst,memory_rst,source_quiesced,source_recovery,source_ready,source_preload,source_done,source_release;
    logic source_slot,m_byte_valid,m_byte_last,m_byte_ready;
    logic source_context_owned, completion_candidate, can_publish;
    av1_encoder_link source_link();
    logic [7:0] source_status,m_byte;
    logic [31:0] source_lease;
    logic [1:0] pending,terminal,revoked;
    logic [31:0] lease[2],ticket[2],next_ticket;
    logic [23:0] output_offset[2];
    logic [7:0] status[2];
    logic [16:0] length[2];
    logic valid_range,accept,capture_busy,capture_slot,active_tuple,complete,output_fault;
    logic writer_start,writer_start_ready,writer_ready,writer_done;
    logic [7:0] writer_status;
    logic [16:0] writer_bytes;
    logic c_awvalid,c_awready,c_wvalid,c_wready,c_bvalid,c_bready;
    logic [32:0] c_awaddr;
    logic [255:0] c_wdata;
    logic [31:0] c_wstrb;
    logic [1:0] c_bresp;
    logic [6:0] c_bid;
    logic p_awvalid,p_awready,p_wvalid,p_wready,p_bready;
    logic [32:0] p_awaddr;
    logic [6:0] p_awid;
    logic [255:0] p_wdata;
    logic [31:0] p_wstrb;
    logic e_awvalid,e_awready,e_wvalid,e_wready,e_bvalid,e_bready;
    logic [32:0] e_awaddr;
    logic [255:0] e_wdata;
    logic [31:0] e_wstrb;
    logic write_locked, held_egress, egress_priority, use_egress, aw_sent, w_sent, pair_sent, invalid_b, b_fault;
    logic egress_issued, egress_retires, egress_b_owned;
    logic [2:0] egress_b_pending;
    logic memory_qualified, ready_codec;

    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_codec(.clk,.reset_in(rst),.reset_out(codec_rst));
    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_memory(.clk(memory_clk),.reset_in(rst),.reset_out(memory_rst));
    altera_std_synchronizer_nocut #(.depth(3)) bus_fault_sync (
        .clk,.reset_n(!codec_rst),.din(invalid_b),.dout(b_fault));
    always_ff @(posedge memory_clk) memory_qualified <= memory_ready && !memory_rst;
    altera_std_synchronizer_nocut #(.depth(3)) ready_sync (
        .clk,.reset_n(!codec_rst),.din(memory_qualified),.dout(ready_codec));

    function automatic logic cancel_matches(input logic slot);
        return cancel_valid && cancel_slot == slot && pending[slot] && !terminal[slot] && cancel_lease == lease[slot];
    endfunction

    assign valid_range = cmd_output_offset[4:0] == 0 && cmd_output_offset >= (cmd_slot ? OUTPUT1 : OUTPUT0) &&
                         {1'b0,cmd_output_offset} + 25'h10000 <= (cmd_slot ? LIMIT1 : LIMIT0);
    wire slot_available = !codec_rst && ready_codec && !quiesce && !recovery_required &&
                          !pending[cmd_slot] && !output_leases[cmd_slot];
    // The packet and HD ownership of a slot both survive until the backend
    // retires that descriptor. The other upload may run without source_ready.
    assign upload_window_ready = dual_packet && slot_available && valid_range && !hd_leases[cmd_slot];
    assign cmd_ready = slot_available && (!valid_range || source_ready);
    assign accept = cmd_valid && cmd_ready;
    assign preload_ready = accept && valid_range && source_preload;
    assign done_slot = !pending[0] || (pending[1] && $signed(ticket[1] - ticket[0]) < 0);
    assign done_valid = !codec_rst && pending[done_slot] && terminal[done_slot];
    assign done_status = status[done_slot];
    assign done_bytes = length[done_slot];
    assign done_output_offset = output_offset[done_slot];
    assign done_lease = lease[done_slot];
    assign recovery_required = !codec_rst && (b_fault || output_fault || source_recovery);
    assign memory_idle = !codec_rst && ready_codec && source_quiesced && pending == 0 && !recovery_required;
    assign quiesced = memory_idle && output_leases == 0;

    assign active_tuple = pending[source_slot] && !terminal[source_slot] && lease[source_slot] == source_lease;
    assign writer_start = !capture_busy && (m_byte_valid || source_done);
    assign m_byte_ready = capture_busy && writer_ready;
    assign completion_candidate = capture_busy && source_done && writer_done;
    assign can_publish = active_tuple && capture_slot == source_slot && writer_status == 0 &&
                         !revoked[capture_slot] && !cancel_matches(capture_slot) && !b_fault && !output_fault && ready_codec;
    assign complete = completion_candidate && (!source_context_owned || encoder_link.publish_ready);
    assign encoder_link.request = source_link.request;
    assign encoder_link.pixel_valid = source_link.pixel_valid;
    assign encoder_link.pixels = source_link.pixels;
    assign encoder_link.byte_ready = source_link.byte_ready;
    assign encoder_link.abort_frame = source_link.abort_frame;
    assign encoder_link.publish = completion_candidate && source_context_owned;
    assign encoder_link.publish_ok = can_publish;
    assign encoder_link.reset_context = reset_context;
    assign source_link.grant = encoder_link.grant;
    assign source_link.pixel_ready = encoder_link.pixel_ready;
    assign source_link.byte_valid = encoder_link.byte_valid;
    assign source_link.byte_last = encoder_link.byte_last;
    assign source_link.byte_data = encoder_link.byte_data;
    assign source_link.publish_ready = encoder_link.publish_ready;
    assign source_link.error = encoder_link.error;
    assign source_release = complete;

    always_ff @(posedge clk) begin
        if (codec_rst) begin
            pending <= 0;
            terminal <= 0;
            revoked <= 0;
            output_leases <= 0;
            next_ticket <= 0;
            capture_busy <= 0;
            output_fault <= 0;
        end else begin
            if (!ready_codec && (capture_busy || output_leases != 0)) output_fault <= 1;
            if (release_valid && output_leases[release_slot] && release_lease == lease[release_slot])
                output_leases[release_slot] <= 0;
            if (done_valid && done_ready) pending[done_slot] <= 0;
            for (int slot=0; slot<2; slot++)
                if (cancel_matches(1'(slot))) revoked[slot] <= 1;
            if (accept) begin
                lease[cmd_slot] <= cmd_lease;
                ticket[cmd_slot] <= next_ticket;
                next_ticket <= next_ticket + 1'b1;
                output_offset[cmd_slot] <= cmd_output_offset;
                pending[cmd_slot] <= 1;
                terminal[cmd_slot] <= !valid_range;
                revoked[cmd_slot] <= 0;
                length[cmd_slot] <= 0;
                if (!valid_range) status[cmd_slot] <= BAD_RANGE;
            end
            if (writer_start && writer_start_ready) begin
                capture_busy <= 1;
                capture_slot <= source_slot;
                if (!active_tuple) output_fault <= 1;
            end
            if (complete) begin
                capture_busy <= 0;
                if (!active_tuple || capture_slot != source_slot) output_fault <= 1;
                terminal[capture_slot] <= 1;
                if (!active_tuple || capture_slot != source_slot || writer_status != 0 ||
                    revoked[capture_slot] || cancel_matches(capture_slot) || b_fault || output_fault || !ready_codec) begin
                    status[capture_slot] <= !active_tuple || capture_slot != source_slot || b_fault || output_fault || !ready_codec ? BAD_CONTEXT :
                                            writer_status != 0 ? writer_status : CANCELED;
                    length[capture_slot] <= 0;
                end else begin
                    status[capture_slot] <= 0;
                    length[capture_slot] <= writer_bytes;
                    output_leases[capture_slot] <= 1;
                end
            end
        end
    end

    prores_memory_av1_shared source (
        .clk,.memory_clk,.rst,.memory_ready,.quiesce,.allow_overlap,.dual_packet,
        .encoder_link(source_link),.context_owned(source_context_owned),
        .quiesced(source_quiesced),.recovery_required(source_recovery),
        .cmd_valid(accept && valid_range),.cmd_ready(source_ready),.cmd_bytes,.cmd_slot,.cmd_lease,
        .preload_valid,.preload_ready(source_preload),.preload_bytes,.preload_lease,
        .expire_valid(cancel_valid),.expire_slot(cancel_slot),.expire_lease(cancel_lease),.leases(hd_leases),
        .decode_started,.decode_slot,.scale_started,.scale_slot,.read_started,.read_slot,
        .lease_released(),.released_slot(),.observed_pixel_valid(),.observed_pixel(),
        .byte_valid(m_byte_valid),.byte_last(m_byte_last),.byte_ready(m_byte_ready),.byte_data(m_byte),
        .done_valid(source_done),.done_ready(source_release),.done_status(source_status),.done_slot(source_slot),.done_lease(source_lease),
        .awvalid(p_awvalid),.wvalid(p_wvalid),.bready(p_bready),.awready(p_awready),.wready(p_wready),.bvalid(bvalid && bid < 2),
        .awaddr(p_awaddr),.awid(p_awid),.wdata(p_wdata),.wstrb(p_wstrb),.bresp,.bid,
        .arvalid,.rready,.arready,.rvalid,.rlast,.araddr,.arlen,.arid,.rresp,.rid,.rdata
    );
    prores_av1_egress_writer writer (
        .clk,.rst(codec_rst),.start_valid(writer_start),.start_ready(writer_start_ready),
        .output_base(APERTURE + {9'd0,output_offset[source_slot]}),
        .cancel(capture_busy && (!active_tuple || revoked[capture_slot] || cancel_matches(capture_slot) ||
                               b_fault || output_fault || !ready_codec)),
        .byte_valid(m_byte_valid),.byte_last(m_byte_last),.byte_ready(writer_ready),.byte_data(m_byte),
        .source_done,.source_status,.done_valid(writer_done),.done_ready(complete),.done_status(writer_status),.done_bytes(writer_bytes),
        .awvalid(c_awvalid),.wvalid(c_wvalid),.bready(c_bready),.awready(c_awready),.wready(c_wready),.bvalid(c_bvalid),
        .awaddr(c_awaddr),.wdata(c_wdata),.wstrb(c_wstrb),.bresp(c_bresp),.bid(c_bid)
    );
    surface_axi_channel #(.WIDTH(33),.DEPTH(4)) aw_queue (
        .s_clk(clk),.s_rst(codec_rst),.s_valid(c_awvalid),.s_ready(c_awready),.s_data(c_awaddr),
        .m_clk(memory_clk),.m_rst(memory_rst),.m_valid(e_awvalid),.m_ready(e_awready),.m_data(e_awaddr));
    surface_axi_channel #(.WIDTH(288),.DEPTH(8)) w_queue (
        .s_clk(clk),.s_rst(codec_rst),.s_valid(c_wvalid),.s_ready(c_wready),.s_data({c_wstrb,c_wdata}),
        .m_clk(memory_clk),.m_rst(memory_rst),.m_valid(e_wvalid),.m_ready(e_wready),.m_data({e_wstrb,e_wdata}));
    surface_axi_channel #(.WIDTH(9),.DEPTH(32)) b_queue (
        .s_clk(memory_clk),.s_rst(memory_rst),.s_valid(e_bvalid),.s_ready(e_bready),.s_data({bid,bresp}),
        .m_clk(clk),.m_rst(codec_rst),.m_valid(c_bvalid),.m_ready(c_bready),.m_data({c_bid,c_bresp}));

    // Preserve all inner IDs and lock the two-channel write pair to one
    // source. Encoder read ID 2 is never a valid B owner; egress uses ID 3.
    assign use_egress = write_locked ? held_egress : (e_awvalid || e_wvalid) &&
                                                    (!(p_awvalid || p_wvalid) || egress_priority);
    assign awvalid = !memory_rst && !aw_sent && (use_egress ? e_awvalid : p_awvalid);
    assign wvalid = !memory_rst && !w_sent && (use_egress ? e_wvalid : p_wvalid);
    assign awaddr = use_egress ? e_awaddr : p_awaddr;
    assign awid = use_egress ? 7'd3 : p_awid;
    assign wdata = use_egress ? e_wdata : p_wdata;
    assign wstrb = use_egress ? e_wstrb : p_wstrb;
    assign e_awready = !memory_rst && use_egress && !aw_sent && awready;
    assign e_wready = !memory_rst && use_egress && !w_sent && wready;
    assign p_awready = !memory_rst && !use_egress && !aw_sent && awready;
    assign p_wready = !memory_rst && !use_egress && !w_sent && wready;
    assign egress_b_owned = !invalid_b && egress_b_pending != 0;
    assign e_bvalid = !memory_rst && bvalid && bid == 3 && egress_b_owned;
    assign bready = !memory_rst && (bid == 3 ? egress_b_owned && e_bready : bid < 2 && p_bready);
    assign pair_sent = (aw_sent || (awvalid && awready)) && (w_sent || (wvalid && wready));
    assign egress_issued = pair_sent && use_egress;
    assign egress_retires = e_bvalid && e_bready;
    always_ff @(posedge memory_clk) begin
        if (memory_rst) begin
            write_locked <= 0;
            egress_priority <= 0;
            aw_sent <= 0;
            w_sent <= 0;
            invalid_b <= 0;
            egress_b_pending <= 0;
        end else begin
            if (bvalid && bid >= 2 && (bid != 3 || !egress_b_owned)) invalid_b <= 1;
            case ({egress_issued,egress_retires})
                2'b10: egress_b_pending <= egress_b_pending + 1'b1;
                2'b01: egress_b_pending <= egress_b_pending - 1'b1;
                default: ;
            endcase
            if (pair_sent) begin
                write_locked <= 0;
                egress_priority <= !use_egress;
                aw_sent <= 0;
                w_sent <= 0;
            end else if (awvalid || wvalid) begin
                write_locked <= 1;
                held_egress <= use_egress;
                if (awvalid && awready) aw_sent <= 1;
                if (wvalid && wready) w_sent <= 1;
            end
        end
    end
endmodule
