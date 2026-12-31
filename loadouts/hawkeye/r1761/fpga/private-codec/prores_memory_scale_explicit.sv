// Decode and scale as one operation, then lease only the committed tight HD
// slot. The existing packet reader and AXI bridge retain their CDC ownership.
module prores_memory_scale_explicit #(parameter int WORKERS = 4) (
    input logic clk, memory_clk, rst, memory_ready, quiesce, allow_overlap, dual_packet,
    output logic quiesced, recovery_required,
    input logic cmd_valid,
    output logic cmd_ready,
    input logic [23:0] cmd_bytes,
    input logic [1:0] cmd_slot,
    input logic cmd_preloaded,
    input logic [31:0] active_persona_epoch, active_stream_epoch,
    input hawkeye_frame_pkg::frame_tag_t cmd_tag,
    output logic cmd_rejected,
    input logic [31:0] cmd_lease,
    input logic preload_valid,
    output logic preload_ready,
    input logic [23:0] preload_bytes,
    input logic [31:0] preload_lease,
    input logic [1:0] preload_slot,
    input hawkeye_frame_pkg::frame_tag_t preload_tag,
    input logic load_valid,
    output logic load_ready,
    input logic [255:0] load_data,
    input logic [31:0] load_strb,
    input logic load_last,
    input logic expire_valid,
    input logic [1:0] expire_slot,
    input logic [31:0] expire_lease,
    input hawkeye_frame_pkg::frame_tag_t expire_tag,
    output logic expire_accepted,
    input logic release_valid,
    input logic [1:0] release_slot,
    input logic [31:0] release_lease,
    input hawkeye_frame_pkg::frame_tag_t release_tag,
    output logic release_accepted,
    output logic [2:0] leases,
    output logic [31:0] lease0, lease1, lease2,
    output logic decode_started, scale_started,
    output logic [1:0] decode_slot, scale_slot,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic [1:0] done_slot,
    output hawkeye_frame_pkg::frame_tag_t done_tag,
    output logic [31:0] done_lease,
    output logic [32:0] done_y, done_uv,
    output logic [31:0] done_pitch,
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
    import p4v2_prores_memory_port::*;
    import hawkeye_frame_pkg::*;
    localparam logic [32:0] PACKET=33'h102000000, HD0=33'h102800000, HD1=33'h102c00000;
    localparam logic [7:0] EXPIRED=8'hec, WRONG_LEASE=8'hed, INVALID_PRELOAD=8'hee, AXI_ERROR=8'hef;
    logic [31:0] epochs [3];
    logic [1:0] first_owner, second_owner, third_owner, owners_used;
    wire retire_owner = done_valid && done_ready;
    // Three lease words. Keep the existing completion snapshot in fabric.
    (* ramstyle = "logic" *) logic [2:0][31:0] job_lease;
    frame_tag_t job_tag [3];
    logic [7:0] status [3];
    logic [2:0] pending, terminal, expired, leased;
    logic done_found, valid_tuple, map_ok, duplicate_owner;
    logic [63:0] mapped_packet, mapped_y;
    logic codec_rst, memory_rst, ready_memory_qualified, ready_codec;
    logic [WORKERS-1:0] codec_worker_rst;
    logic fault_memory, fault_codec, recovery;
    logic accept, valid_lease, valid_preload;
    logic decode_active, packet_ready, packet_done, packet_surface;
    logic [7:0] packet_status;
    logic [32:0] packet_base;
    request_t c, p;
    response_t c_response, p_response;

    p4v2_decoder_codec_reset #(.WORKERS(WORKERS)) rst_codec (.clk, .reset_in(rst), .reset_out(codec_rst), .worker_reset(codec_worker_rst));
    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_memory(.clk(memory_clk),.reset_in(rst),.reset_out(memory_rst));
    always_ff @(posedge memory_clk) ready_memory_qualified <= memory_ready && !memory_rst;
    altera_std_synchronizer_nocut #(.depth(3)) cal_sync (
        .clk,.reset_n(!codec_rst),.din(ready_memory_qualified),.dout(ready_codec));
    altera_std_synchronizer_nocut #(.depth(3)) fault_sync (
        .clk,.reset_n(!codec_rst),.din(fault_memory),.dout(fault_codec));

    p4_codec_slot_map #(.BANK_BASE(64'h102000000)) donor_map (
        .slot(cmd_slot),.valid(map_ok),.packet(mapped_packet),.scratch_y(mapped_y),.scratch_uv(),.encoded());

    function automatic logic [32:0] surface(input logic [1:0] slot);
        case (slot)
            0: return HD0;
            1: return HD1;
            default: return 33'h104400000;
        endcase
    endfunction

    function automatic logic expires_now(input logic [1:0] slot);
        return expire_valid && expire_slot == slot && pending[slot] && !terminal[slot]
               && !expired[slot] && expire_lease == job_lease[slot] && expire_tag == job_tag[slot];
    endfunction

    assign recovery_required = !codec_rst && (recovery || fault_codec);
    assign valid_lease = cmd_slot < 3 && cmd_lease > epochs[cmd_slot] &&
                         (epochs[cmd_slot] == 0 || cmd_tag.persona_epoch != job_tag[cmd_slot].persona_epoch ||
                          cmd_tag.stream_epoch != job_tag[cmd_slot].stream_epoch ||
                          cmd_tag.sequence_id > job_tag[cmd_slot].sequence_id);
    always_comb begin
        duplicate_owner = 0;
        for (int slot=0; slot<3; slot++)
            if ((pending[slot] || leased[slot]) && cmd_tag == job_tag[slot]) duplicate_owner = 1;
    end
    assign valid_preload = cmd_preloaded && preload_valid && preload_lease == cmd_lease &&
                           preload_slot == cmd_slot && preload_tag == cmd_tag && preload_bytes == cmd_bytes;
    assign valid_tuple = map_ok && valid_lease && !duplicate_owner && valid_preload && cmd_bytes >= 36 && cmd_bytes <= 24'h3fff80 &&
                         cmd_tag.persona_epoch == active_persona_epoch && cmd_tag.stream_epoch == active_stream_epoch;
    assign cmd_ready = !codec_rst && !quiesce && ready_codec && !recovery_required && packet_ready &&
                       !decode_active && valid_tuple && (allow_overlap || pending == 0) &&
                       !pending[cmd_slot] && !leased[cmd_slot];
    assign cmd_rejected = !codec_rst && cmd_valid && !valid_tuple;
    assign accept = cmd_valid && cmd_ready;
    assign preload_ready = accept;
    assign quiesced = !codec_rst && !decode_active && pending == 0 && !recovery_required;
    assign release_accepted = !codec_rst && release_valid && release_slot < 3 && !pending[release_slot] &&
                              leased[release_slot] && release_lease == epochs[release_slot] &&
                              release_tag == job_tag[release_slot];
    always_comb begin
        expire_accepted = 0;
        for (int slot=0; slot<3; slot++)
            if (!codec_rst && expires_now(2'(slot))) expire_accepted = 1;
    end
    // A pending owner is removed only by done_valid && done_ready.
    // accept requires a distinct free slot. Even an expired owner must
    // complete in order, so ticket age is equivalent to insertion order.
    assign done_found = owners_used != 0;
    assign done_slot = done_found ? first_owner : 2'd0;
    always_ff @(posedge clk) begin
        if(codec_rst) begin
            owners_used <= 0;
            first_owner <= 0; second_owner <= 0; third_owner <= 0;
        end else begin
            case ({accept,retire_owner})
                2'b10: begin
                    owners_used <= owners_used + 1'b1;
                    case(owners_used)
                        0: first_owner <= cmd_slot;
                        1: second_owner <= cmd_slot;
                        default: third_owner <= cmd_slot;
                    endcase
                end
                2'b01: begin
                    owners_used <= owners_used - 1'b1;
                    first_owner <= second_owner;
                    second_owner <= third_owner;
                end
                2'b11: begin
                    first_owner <= owners_used == 1 ? cmd_slot : second_owner;
                    second_owner <= owners_used == 2 ? cmd_slot : third_owner;
                    third_owner <= cmd_slot;
                end
                default: ;
            endcase
        end
    end
    assign done_valid = !codec_rst && done_found && terminal[done_slot];
    assign done_status = status[done_slot];
    assign done_lease = job_lease[done_slot];
    assign done_tag = job_tag[done_slot];
    assign done_y = surface(done_slot);
    assign done_uv = done_y + 33'd2073600;
    assign done_pitch = 32'd1920;
    assign leases = leased;
    assign lease0 = epochs[0];
    assign lease1 = epochs[1];
    assign lease2 = epochs[2];
    assign scale_started = decode_started;
    assign scale_slot = decode_slot;

    always_ff @(posedge clk) begin
        if (codec_rst) begin
            for (int slot=0; slot<3; slot++) begin
                epochs[slot] <= 0;
                job_tag[slot] <= '0;
            end
            pending <= 0;
            terminal <= 0;
            expired <= 0;
            leased <= 0;
            decode_active <= 0;
            recovery <= 0;
        end else begin
            if (fault_codec || (!ready_codec && (decode_active || leased != 0))) recovery <= 1;
            if (release_accepted)
                leased[release_slot] <= 0;
            if (done_valid && done_ready) pending[done_slot] <= 0;
            if (accept) begin
                pending[cmd_slot] <= 1;
                job_lease[cmd_slot] <= cmd_lease;
                expired[cmd_slot] <= 0;
                terminal[cmd_slot] <= 0;
                epochs[cmd_slot] <= cmd_lease;
                job_tag[cmd_slot] <= cmd_tag;
                decode_active <= 1;
                decode_slot <= cmd_slot;
            end
            for (int slot=0; slot<3; slot++) begin
                if (expires_now(2'(slot))) expired[slot] <= 1;
            end
            if (packet_done && decode_active) begin
                decode_active <= 0;
                terminal[decode_slot] <= 1;
                if (recovery_required || !ready_codec) status[decode_slot] <= AXI_ERROR;
                else if (expired[decode_slot] || expires_now(decode_slot)) status[decode_slot] <= EXPIRED;
                else if (!packet_surface) status[decode_slot] <= packet_status;
                else if (packet_base != surface(decode_slot)) status[decode_slot] <= WRONG_LEASE;
                else begin
                    leased[decode_slot] <= 1;
                    status[decode_slot] <= 0;
                end
            end
        end
    end

    prores_packet_ddr_explicit #(.WORKERS(WORKERS),.EXPLICIT_SLOT(1),.PACKET_BASE(PACKET),.SURFACE0(HD0),
                                  .SURFACE1(HD1),.SURFACE2(33'h104400000),.USE_WORKER_RESET_REPLICAS(1'b1)) packet (
        .clk,.rst(codec_rst),.codec_worker_rst,.quiesce(1'b0),.quiesced(),
        .cancel_load(decode_active && (expired[decode_slot] || recovery_required || !ready_codec)),
        .cmd_valid(accept),.cmd_ready(packet_ready),.cmd_bytes,.cmd_slot(1'b0),.cmd_preloaded,.dual_packet,
        .cmd_physical_slot(cmd_slot),.cmd_packet_donor_base(mapped_packet[32:0]),.cmd_surface_donor_base(mapped_y[32:0]),
        .load_valid,.load_ready,.load_data,.load_strb,.load_last,.decode_started,
        .done_valid(packet_done),.done_ready(decode_active),.done_status(packet_status),
        .surface_valid(packet_surface),.published_base(packet_base),
        .awvalid(c.awvalid),.awready(c_response.awready),.awaddr(c.awaddr),
        .wvalid(c.wvalid),.wready(c_response.wready),.wdata(c.wdata),.wstrb(c.wstrb),
        .bvalid(c_response.bvalid),.bready(c.bready),.bresp(c_response.bresp),.bid(7'd0),
        .arvalid(c.arvalid),.arready(c_response.arready),.araddr(c.araddr),.arlen(c.arlen),
        .rvalid(c_response.rvalid),.rready(c.rready),.rlast(c_response.rlast),
        .rresp(c_response.rresp),.rid(7'd0),.rdata(c_response.rdata)
    );
    p4v2_surface_axi_clock_bridge bridge (
        .codec_clk(clk),.codec_rst,.memory_clk,.memory_rst,
        .c_arvalid(c.arvalid),.c_arready(c_response.arready),.c_araddr(c.araddr),.c_arlen(c.arlen),
        .c_rvalid(c_response.rvalid),.c_rlast(c_response.rlast),.c_rready(c.rready),
        .c_rresp(c_response.rresp),.c_rid(),.c_rdata(c_response.rdata),
        .c_awvalid(c.awvalid),.c_awready(c_response.awready),.c_awaddr(c.awaddr),
        .c_wvalid(c.wvalid),.c_wready(c_response.wready),.c_wdata(c.wdata),.c_wstrb(c.wstrb),
        .c_bvalid(c_response.bvalid),.c_bready(c.bready),.c_bresp(c_response.bresp),.c_bid(),
        .arvalid(p.arvalid),.arready(p_response.arready),.araddr(p.araddr),.arlen(p.arlen),
        .rvalid(p_response.rvalid),.rlast(p_response.rlast),.rready(p.rready),
        .rresp(p_response.rresp),.rid(7'd0),.rdata(p_response.rdata),
        .awvalid(p.awvalid),.awready(p_response.awready),.awaddr(p.awaddr),
        .wvalid(p.wvalid),.wready(p_response.wready),.wdata(p.wdata),.wstrb(p.wstrb),
        .bvalid(p_response.bvalid),.bready(p.bready),.bresp(p_response.bresp),.bid(7'd0)
    );
    p4v2_prores_memory_arbiter bus (
        .clk(memory_clk),.rst(memory_rst),.decoder(p),.scaler('0),.decoder_response(p_response),.scaler_response(),
        .fault(fault_memory),.awvalid,.wvalid,.bready,.awready,.wready,.bvalid,.awaddr,.awid,.wdata,.wstrb,.bresp,.bid,
        .arvalid,.rready,.arready,.rvalid,.rlast,.araddr,.arlen,.arid,.rresp,.rid,.rdata
    );
endmodule

// The platform reset macro has two protected stages and a third output
// register. All codec consumers keep the same assertion and release edges.
// Only replicate the last stage, so no lane independently samples release.
module p4v2_decoder_codec_reset #(parameter int WORKERS = 4) (
    input logic clk, reset_in,
    output logic reset_out,
    output logic [WORKERS-1:0] worker_reset
);
    (* ASYNC_REG = "TRUE", preserve, dont_retime,
       altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] altera_reset_synchronizer_int_chain;
    (* preserve, dont_merge, dont_retime *) logic altera_reset_synchronizer_int_chain_out;
    (* preserve, dont_merge, dont_retime *) logic [WORKERS-1:0] worker_reset_q;

    always_ff @(posedge clk or posedge reset_in) begin
        if (reset_in) begin
            altera_reset_synchronizer_int_chain <= 2'b11;
            altera_reset_synchronizer_int_chain_out <= 1'b1;
            worker_reset_q <= '1;
        end else begin
            altera_reset_synchronizer_int_chain <= {1'b0, altera_reset_synchronizer_int_chain[1]};
            altera_reset_synchronizer_int_chain_out <= altera_reset_synchronizer_int_chain[0];
            worker_reset_q <= {WORKERS{altera_reset_synchronizer_int_chain[0]}};
        end
    end

    assign reset_out = altera_reset_synchronizer_int_chain_out;
    assign worker_reset = worker_reset_q;
endmodule
