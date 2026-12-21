// Decode and scale as one operation, then lease only the committed tight HD
// slot. The existing packet reader and AXI bridge retain their CDC ownership.
module p4v2_prores_memory_scale (
    input logic clk, memory_clk, rst, memory_ready, quiesce, allow_overlap, dual_packet,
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
    output logic decode_started, decode_slot, scale_started, scale_slot,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic done_slot,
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
    localparam logic [32:0] PACKET=33'h102000000, HD0=33'h102800000, HD1=33'h102c00000;
    localparam logic [7:0] EXPIRED=8'hec, WRONG_LEASE=8'hed, INVALID_PRELOAD=8'hee, AXI_ERROR=8'hef;
    logic [31:0] epochs [2], ticket [2], next_ticket;
    logic [1:0][31:0] job_lease;
    logic [7:0] status [2];
    logic [1:0] pending, terminal, expired, leased;
    logic codec_rst, memory_rst, ready_memory_qualified, ready_codec;
    logic fault_memory, fault_codec, recovery;
    logic accept, valid_lease, valid_preload;
    logic decode_active, packet_ready, packet_done, packet_surface;
    logic [7:0] packet_status;
    logic [32:0] packet_base;
    request_t c, p;
    response_t c_response, p_response;

    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_codec(.clk,.reset_in(rst),.reset_out(codec_rst));
    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_memory(.clk(memory_clk),.reset_in(rst),.reset_out(memory_rst));
    always_ff @(posedge memory_clk) ready_memory_qualified <= memory_ready && !memory_rst;
    altera_std_synchronizer_nocut #(.depth(3)) cal_sync (
        .clk,.reset_n(!codec_rst),.din(ready_memory_qualified),.dout(ready_codec));
    altera_std_synchronizer_nocut #(.depth(3)) fault_sync (
        .clk,.reset_n(!codec_rst),.din(fault_memory),.dout(fault_codec));

    function automatic logic expires_now(input logic slot);
        return expire_valid && expire_slot == slot && pending[slot] && !terminal[slot]
               && expire_lease == job_lease[slot];
    endfunction

    assign recovery_required = !codec_rst && (recovery || fault_codec);
    assign valid_lease = cmd_lease > epochs[cmd_slot];
    assign valid_preload = !cmd_preloaded || (preload_valid && preload_lease == cmd_lease && preload_bytes == cmd_bytes);
    assign cmd_ready = !codec_rst && !quiesce && ready_codec && !recovery_required && packet_ready &&
                       !decode_active && (allow_overlap || pending == 0) && !pending[cmd_slot] && !leased[cmd_slot];
    assign accept = cmd_valid && cmd_ready;
    assign preload_ready = accept && valid_lease && valid_preload && cmd_preloaded && cmd_bytes >= 36 && cmd_bytes <= 24'h800000;
    assign quiesced = !codec_rst && !decode_active && pending == 0 && !recovery_required;
    assign done_slot = !pending[0] || (pending[1] && $signed(ticket[1] - ticket[0]) < 0);
    assign done_valid = !codec_rst && pending[done_slot] && terminal[done_slot];
    assign done_status = status[done_slot];
    assign done_lease = job_lease[done_slot];
    assign done_y = done_slot ? HD1 : HD0;
    assign done_uv = done_y + 33'd2073600;
    assign done_pitch = 32'd1920;
    assign leases = leased;
    assign lease0 = epochs[0];
    assign lease1 = epochs[1];
    assign scale_started = decode_started;
    assign scale_slot = decode_slot;

    always_ff @(posedge clk) begin
        if (codec_rst) begin
            epochs[0] <= 0;
            epochs[1] <= 0;
            next_ticket <= 0;
            pending <= 0;
            terminal <= 0;
            expired <= 0;
            leased <= 0;
            decode_active <= 0;
            recovery <= 0;
        end else begin
            if (fault_codec || (!ready_codec && (decode_active || leased != 0))) recovery <= 1;
            if (release_valid && leased[release_slot] && release_lease == epochs[release_slot])
                leased[release_slot] <= 0;
            if (done_valid && done_ready) pending[done_slot] <= 0;
            if (accept) begin
                pending[cmd_slot] <= 1;
                job_lease[cmd_slot] <= cmd_lease;
                ticket[cmd_slot] <= next_ticket;
                next_ticket <= next_ticket + 1'b1;
                expired[cmd_slot] <= 0;
                terminal[cmd_slot] <= !valid_lease || !valid_preload;
                if (!valid_lease || !valid_preload) status[cmd_slot] <= valid_lease ? INVALID_PRELOAD : WRONG_LEASE;
                else begin
                    epochs[cmd_slot] <= cmd_lease;
                    decode_active <= 1;
                    decode_slot <= cmd_slot;
                end
            end
            for (int slot=0; slot<2; slot++) begin
                if (expires_now(1'(slot))) expired[slot] <= 1;
            end
            if (packet_done && decode_active) begin
                decode_active <= 0;
                terminal[decode_slot] <= 1;
                if (recovery_required || !ready_codec) status[decode_slot] <= AXI_ERROR;
                else if (expired[decode_slot] || expires_now(decode_slot)) status[decode_slot] <= EXPIRED;
                else if (!packet_surface) status[decode_slot] <= packet_status;
                else if (packet_base != (decode_slot ? HD1 : HD0)) status[decode_slot] <= WRONG_LEASE;
                else begin
                    leased[decode_slot] <= 1;
                    status[decode_slot] <= 0;
                end
            end
        end
    end

    p4v2_prores_packet_ddr #(.PACKET_BASE(PACKET),.SURFACE0(HD0),.SURFACE1(HD1)) packet (
        .clk,.rst(codec_rst),.quiesce(1'b0),.quiesced(),
        .cancel_load(decode_active && (expired[decode_slot] || recovery_required || !ready_codec)),
        .cmd_valid(accept && valid_lease && valid_preload),.cmd_ready(packet_ready),.cmd_bytes,.cmd_slot,.cmd_preloaded,.dual_packet,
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
