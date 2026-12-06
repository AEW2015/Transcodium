// Native ProRes remains on clk; the paired NV12 scaler and arbiter run on
// memory_clk. A distinct slot can decode while the other is being scaled.
module prores_memory_scale (
    input logic clk, memory_clk, rst, memory_ready, quiesce, allow_overlap,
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
    output logic [6:0] arid,
    input logic [1:0] rresp,
    input logic [6:0] rid,
    input logic [255:0] rdata
);
    import prores_memory_port::*;
    localparam logic [32:0] PACKET=33'h102000000, UHD0=33'h100000000, UHD1=33'h101000000;
    localparam logic [32:0] HD0=33'h102800000, HD1=33'h102c00000, HD_UV=33'h220000;
    localparam logic [31:0] PITCH=2049;
    localparam logic [7:0] EXPIRED=8'hec, WRONG_LEASE=8'hed, INVALID_PRELOAD=8'hee, SCALE_ERROR=8'hef;
    typedef enum logic [2:0] {FREE, DECODING, UHD_READY, SCALING, LEASED} slot_state_t;
    slot_state_t slot_state [2];
    logic [31:0] epochs [2], ticket [2], next_ticket;
    // Two independently written lease words. Keep them in local registers
    // because the same words also feed the slot identity checks.
    logic [1:0][31:0] job_lease;
    logic [7:0] status [2];
    logic [1:0] pending, terminal, expired;
    logic codec_rst, memory_rst, ready_memory_qualified, ready_codec;
    logic fault_memory, fault_codec, recovery, host_active, memory_active;
    logic accept, valid_lease, valid_preload, have_ready, next_scale;
    logic decode_active, packet_ready, packet_done, packet_surface;
    logic scale_active, issued_slot, host_submit, host_submit_ready, host_complete, host_complete_ready;
    logic [7:0] packet_status;
    logic [32:0] packet_base;
    logic [32:0] memory_command;
    logic [41:0] host_result;
    logic memory_submit, memory_complete_ready, scaling_ready, scaling_done, scaling_error, scaling_recovery;
    logic active_scale_slot;
    logic [31:0] active_scale_lease;
    logic [32:0] scale_src, scale_dst;
    logic [7:0] decoder_arlen;
    request_t c, p, s;
    response_t c_response, p_response, s_response;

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
    assign have_ready = slot_state[0] == UHD_READY || slot_state[1] == UHD_READY;
    assign next_scale = slot_state[1] == UHD_READY;
    assign valid_lease = cmd_lease > epochs[cmd_slot];
    assign valid_preload = !cmd_preloaded || (preload_valid && preload_lease == cmd_lease && preload_bytes == cmd_bytes);
    assign cmd_ready = !codec_rst && !quiesce && host_active && ready_codec && !recovery_required && packet_ready &&
                       !decode_active && !have_ready && (allow_overlap || (!scale_active && pending == 0)) &&
                       !pending[cmd_slot] && slot_state[cmd_slot] == FREE;
    assign accept = cmd_valid && cmd_ready;
    assign preload_ready = accept && valid_lease && valid_preload && cmd_preloaded && cmd_bytes >= 36 && cmd_bytes <= 24'h800000;
    assign quiesced = !codec_rst && !decode_active && !scale_active && !have_ready && pending == 0 && !recovery_required;
    assign host_submit = host_active && !scale_active && have_ready && ready_codec && !recovery_required &&
                         !expired[next_scale] && !expires_now(next_scale);
    assign host_complete_ready = scale_active;
    assign done_slot = !pending[0] || (pending[1] && $signed(ticket[1] - ticket[0]) < 0);
    assign done_valid = !codec_rst && pending[done_slot] && terminal[done_slot];
    assign done_status = status[done_slot];
    assign done_lease = job_lease[done_slot];
    assign done_y = done_slot ? HD1 : HD0;
    assign done_uv = done_y + HD_UV;
    assign done_pitch = PITCH;
    assign leases = {slot_state[1] == LEASED,slot_state[0] == LEASED};
    assign lease0 = epochs[0];
    assign lease1 = epochs[1];

    always_ff @(posedge clk) begin
        if (codec_rst) begin
            slot_state[0] <= FREE;
            slot_state[1] <= FREE;
            epochs[0] <= 0;
            epochs[1] <= 0;
            next_ticket <= 0;
            pending <= 0;
            terminal <= 0;
            expired <= 0;
            decode_active <= 0;
            scale_active <= 0;
            recovery <= 0;
        end else begin
            if (fault_codec || (!ready_codec && (decode_active || scale_active || have_ready))) recovery <= 1;
            if (release_valid && leases[release_slot] && release_lease == epochs[release_slot])
                slot_state[release_slot] <= FREE;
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
                    slot_state[cmd_slot] <= DECODING;
                    decode_active <= 1;
                    decode_slot <= cmd_slot;
                end
            end
            for (int slot=0; slot<2; slot++) begin
                if (expires_now(1'(slot))) expired[slot] <= 1;
                if (slot_state[slot] == UHD_READY &&
                    (expired[slot] || expires_now(1'(slot)) || recovery_required)) begin
                    slot_state[slot] <= FREE;
                    terminal[slot] <= 1;
                    status[slot] <= recovery_required ? SCALE_ERROR : EXPIRED;
                end
            end
            if (packet_done && decode_active) begin
                decode_active <= 0;
                if (expired[decode_slot] || expires_now(decode_slot) || recovery_required || !ready_codec ||
                    !packet_surface || packet_base != (decode_slot ? UHD1 : UHD0)) begin
                    slot_state[decode_slot] <= FREE;
                    terminal[decode_slot] <= 1;
                    status[decode_slot] <= (recovery_required || !ready_codec) ? SCALE_ERROR :
                                           (expired[decode_slot] || expires_now(decode_slot)) ? EXPIRED :
                                           packet_surface ? WRONG_LEASE : packet_status;
                end else slot_state[decode_slot] <= UHD_READY;
            end
            if (host_submit && host_submit_ready) begin
                scale_active <= 1;
                issued_slot <= next_scale;
                slot_state[next_scale] <= SCALING;
            end
            if (host_complete && host_complete_ready) begin
                scale_active <= 0;
                terminal[issued_slot] <= 1;
                if (host_result[41:9] != {issued_slot,job_lease[issued_slot]} || host_result[0]) recovery <= 1;
                if (host_result[41:9] != {issued_slot,job_lease[issued_slot]} || host_result[8:0] != 0 ||
                    recovery_required || !ready_codec || expired[issued_slot] || expires_now(issued_slot)) begin
                    slot_state[issued_slot] <= FREE;
                    status[issued_slot] <= (host_result[41:9] != {issued_slot,job_lease[issued_slot]}) ? WRONG_LEASE :
                                           (host_result[8:0] != 0 || recovery_required || !ready_codec) ? SCALE_ERROR : EXPIRED;
                end else begin
                    slot_state[issued_slot] <= LEASED;
                    status[issued_slot] <= 0;
                end
            end
        end
    end

    packet_cdc #(.CMD_BITS(33),.COMPLETION_BITS(42)) scaler_mailbox (
        .host_clk(clk),.codec_clk(memory_clk),.flush_async(rst),.host_active,.codec_active(memory_active),
        .host_submit_valid(host_submit),.host_submit_ready(host_submit_ready),.host_submit_data({next_scale,job_lease[next_scale]}),
        .codec_submit_valid(memory_submit),.codec_submit_ready(scaling_ready),.codec_submit_data(memory_command),
        .codec_done_valid(scaling_done),.codec_done_ready(memory_complete_ready),
        .codec_done_data({active_scale_slot,active_scale_lease,scaling_error ? SCALE_ERROR : 8'd0,scaling_recovery}),
        .host_done_valid(host_complete),.host_done_ready(host_complete_ready),.host_done_data(host_result)
    );
    assign scale_started = !memory_rst && memory_active && memory_submit && scaling_ready;
    assign scale_slot = scale_started ? memory_command[32] : active_scale_slot;
    always_ff @(posedge memory_clk)
        if (scale_started) {active_scale_slot,active_scale_lease} <= memory_command;
    assign scale_src = memory_command[32] ? UHD1 : UHD0;
    assign scale_dst = memory_command[32] ? HD1 : HD0;

    prores_packet_ddr #(.PACKET_BASE(PACKET),.SURFACE0(UHD0),.SURFACE1(UHD1)) packet (
        .clk,.rst(codec_rst),.quiesce(1'b0),.quiesced(),
        // A matching expiry has already reached the slot FSM. The internal
        // decoder sees the latched copy. Its writes remain provisional until
        // packet_done, where the terminal decision still checks live expiry.
        .cancel_load(decode_active && (expired[decode_slot] || recovery_required || !ready_codec)),
        .cmd_valid(accept && valid_lease && valid_preload),.cmd_ready(packet_ready),.cmd_bytes,.cmd_slot,.cmd_preloaded,
        .load_valid,.load_ready,.load_data,.load_strb,.load_last,.decode_started,
        .done_valid(packet_done),.done_ready(decode_active),.done_status(packet_status),
        .surface_valid(packet_surface),.published_base(packet_base),
        .awvalid(c.awvalid),.awready(c_response.awready),.awaddr(c.awaddr),
        .wvalid(c.wvalid),.wready(c_response.wready),.wdata(c.wdata),.wstrb(c.wstrb),
        .bvalid(c_response.bvalid),.bready(c.bready),.bresp(c_response.bresp),.bid(7'd0),
        .arvalid(c.arvalid),.arready(c_response.arready),.araddr(c.araddr),
        .rvalid(c_response.rvalid),.rready(c.rready),.rlast(c_response.rlast),
        .rresp(c_response.rresp),.rid(7'd0),.rdata(c_response.rdata)
    );
    nv12_axi_scaler_paired scale (
        .clk(memory_clk),.rst(memory_rst),.memory_ready(ready_memory_qualified),
        .cmd_valid(memory_submit && memory_active),.cmd_ready(scaling_ready),
        .cmd_width(16'd3840),.cmd_height(16'd2160),.src_y(scale_src),.src_uv(scale_src+33'd8294400),
        .dst_y(scale_dst),.dst_uv(scale_dst+HD_UV),.src_y_pitch(32'd3840),.src_uv_pitch(32'd3840),
        .dst_y_pitch(PITCH),.dst_uv_pitch(PITCH),.done_valid(scaling_done),.done_ready(memory_complete_ready),
        .done_error(scaling_error),.recovery_required(scaling_recovery),
        .awvalid(s.awvalid),.awready(s_response.awready),.awaddr(s.awaddr),
        .wvalid(s.wvalid),.wready(s_response.wready),.wdata(s.wdata),.wstrb(s.wstrb),
        .bvalid(s_response.bvalid),.bready(s.bready),.bresp(s_response.bresp),
        .arvalid(s.arvalid),.arready(s_response.arready),.araddr(s.araddr),
        .rvalid(s_response.rvalid),.rready(s.rready),.rlast(s_response.rlast),
        .rresp(s_response.rresp),.rdata(s_response.rdata),.reads_drained(),.read_beats(),.write_beats()
    );
    surface_axi_clock_bridge bridge (
        .codec_clk(clk),.codec_rst,.memory_clk,.memory_rst,
        .c_arvalid(c.arvalid),.c_arready(c_response.arready),.c_araddr(c.araddr),.c_arlen(8'd0),
        .c_rvalid(c_response.rvalid),.c_rlast(c_response.rlast),.c_rready(c.rready),
        .c_rresp(c_response.rresp),.c_rid(),.c_rdata(c_response.rdata),
        .c_awvalid(c.awvalid),.c_awready(c_response.awready),.c_awaddr(c.awaddr),
        .c_wvalid(c.wvalid),.c_wready(c_response.wready),.c_wdata(c.wdata),.c_wstrb(c.wstrb),
        .c_bvalid(c_response.bvalid),.c_bready(c.bready),.c_bresp(c_response.bresp),.c_bid(),
        .arvalid(p.arvalid),.arready(p_response.arready),.araddr(p.araddr),.arlen(decoder_arlen),
        .rvalid(p_response.rvalid),.rlast(p_response.rlast),.rready(p.rready),
        .rresp(p_response.rresp),.rid(7'd0),.rdata(p_response.rdata),
        .awvalid(p.awvalid),.awready(p_response.awready),.awaddr(p.awaddr),
        .wvalid(p.wvalid),.wready(p_response.wready),.wdata(p.wdata),.wstrb(p.wstrb),
        .bvalid(p_response.bvalid),.bready(p.bready),.bresp(p_response.bresp),.bid(7'd0)
    );
    prores_memory_arbiter bus (
        .clk(memory_clk),.rst(memory_rst),.decoder(p),.scaler(s),.decoder_response(p_response),.scaler_response(s_response),
        .fault(fault_memory),.awvalid,.wvalid,.bready,.awready,.wready,.bvalid,.awaddr,.awid,.wdata,.wstrb,.bresp,.bid,
        .arvalid,.rready,.arready,.rvalid,.rlast,.araddr,.arid,.rresp,.rid,.rdata
    );
endmodule
