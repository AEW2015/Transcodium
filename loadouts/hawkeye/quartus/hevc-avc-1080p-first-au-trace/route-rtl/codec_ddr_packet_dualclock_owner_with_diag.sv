// Descriptor and codec share clk. Both clients cross through separate
// AXI FIFOs into the memory-clock exclusive owner.
module codec_ddr_packet_dualclock_owner_with_diag (
    input logic clk, memory_clk, rst, flush, memory_ready,
    input logic command_valid,
    output logic command_ready,
    input logic [23:0] input_offset, output_offset,
    input logic [16:0] input_bytes,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic [16:0] output_bytes,
    output logic borrow_memory, memory_granted, scratch_owner,
    output logic codec_flush, codec_quiet, scratch_quiet, reference_valid,
    input logic backend_quiesce,
    output logic backend_idle, backend_quiesced,
    output logic committed_bank, recovery_required,
    output logic decoded_fire, observed_ref_fire, observed_ref_wait, observed_write_wait,
    output logic [63:0] decoded_pixels, observed_ref_sample,
    output logic [31:0] writes_accepted, reads_returned, writes_retired, commits,
    input logic pio_flush, pio_s_valid, pio_s_last,
    input logic [7:0] pio_s_data,
    output logic pio_s_ready,
    output logic pio_byte_valid, pio_byte_last,
    output logic [7:0] pio_byte_data,
    input logic pio_byte_ready,
    output logic pio_done_valid,
    output logic [7:0] pio_done_status,
    input logic pio_done_ready,
    output logic stage_backend_idle,
    output bank2b_axi::request_t memory_request,
    input bank2b_axi::response_t memory_response
);
    logic codec_rst, memory_rst, memory_ready_codec;
    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_codec (
        .clk,.reset_in(rst),.reset_out(codec_rst)
    );
    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_memory (
        .clk(memory_clk),.reset_in(rst),.reset_out(memory_rst)
    );

    bank2b_axi::request_t codec_request, scratch_request, scratch_mem_request;
    bank2b_axi::response_t codec_response, scratch_response, scratch_mem_response;
    logic request_scratch, request_mem, codec_stop_mem, scratch_stop_mem;
    logic codec_stop, scratch_stop, codec_stop_registered, scratch_stop_registered;
    logic codec_ack, scratch_ack, codec_ack_mem, scratch_ack_mem;
    logic stager_ready, stage_done_valid, stage_codec_flush;
    typedef enum logic [1:0] {CODEC_PHASE, WAIT_SCRATCH, SCRATCH_PHASE, WAIT_CODEC} phase_t;
    phase_t phase;
    wire memory_closed_to_codec=phase!=CODEC_PHASE || codec_stop || borrow_memory;
    logic stage_owner, stage_canceled, stage_entry_flush;
    logic pio_active, pio_aborting, pio_switch;
    logic previous_valid, previous_stage;
    wire stage_admit=command_valid && command_ready;
    wire pio_allowed=!stage_owner && !stage_admit && !memory_closed_to_codec &&
                     (!backend_quiesce || pio_active) && !pio_aborting && !pio_switch && !pio_flush &&
                     !(previous_valid && previous_stage);
    wire pio_take=pio_s_valid && pio_s_ready;
    wire pio_finish=pio_done_valid && pio_done_ready;
    wire pio_switch_request=pio_s_valid && !pio_active && !stage_owner && !stage_admit &&
                            !pio_switch && !pio_flush && !backend_quiesce && previous_valid && previous_stage;
    wire pio_owned_flush=pio_flush && !stage_owner &&
                         (pio_active || (previous_valid && !previous_stage) || pio_switch);

    assign stage_backend_idle=!codec_rst && !stage_owner;
    assign command_ready=stager_ready && !backend_quiesce && !memory_closed_to_codec && memory_ready_codec &&
                         !stage_owner && !pio_active && !pio_aborting && !pio_switch && !flush;
    assign done_valid=stage_owner && stage_done_valid;
    assign codec_flush=stage_owner ? stage_codec_flush || stage_entry_flush :
                                    pio_owned_flush || pio_aborting || pio_switch;

    // Reserve the owner at ingress acceptance. A client change clears the
    // reconstructed reference for the new session. Consecutive AUs from one
    // client retain LAST across descriptor/terminal handshakes.
    always_ff @(posedge clk) begin
        if(codec_rst) begin
            stage_owner<=0;
            stage_canceled<=0;
            stage_entry_flush<=0;
            pio_active<=0;
            pio_aborting<=0;
            pio_switch<=0;
            previous_valid<=0;
            previous_stage<=0;
        end else begin
            if(stage_admit) begin
                stage_owner<=1;
                stage_canceled<=0;
                stage_entry_flush<=previous_valid && !previous_stage;
                previous_valid<=1;
                previous_stage<=1;
            end else if(stage_owner) begin
                if(flush) stage_canceled<=1;
                if(stage_entry_flush && codec_bus_idle) stage_entry_flush<=0;
                if((done_valid && done_ready) ||
                   (stage_canceled && stager_ready && !memory_closed_to_codec && scratch_quiet))
                    stage_owner<=0;
            end

            if(pio_switch_request) begin
                pio_switch<=1;
                previous_valid<=0;
            end else if(pio_switch && codec_bus_idle) pio_switch<=0;

            if(pio_take) begin
                pio_active<=1;
                previous_valid<=1;
                previous_stage<=0;
            end else if(pio_owned_flush && pio_active) pio_aborting<=1;
            else if(pio_finish || (pio_aborting && codec_bus_idle)) begin
                pio_active<=0;
                pio_aborting<=0;
            end
        end
    end

    // Complete every request/grant exchange, even if the stager cancels
    // while the request is crossing. Admission stays closed until any
    // late grant has been observed and returned.
    always_ff @(posedge clk) begin
        if(codec_rst) begin
            phase<=CODEC_PHASE;
            request_scratch<=0;
        end else case(phase)
            CODEC_PHASE: if(borrow_memory) begin phase<=WAIT_SCRATCH; request_scratch<=1; end
            WAIT_SCRATCH: if(memory_granted) phase<=SCRATCH_PHASE;
            SCRATCH_PHASE: if(!borrow_memory && scratch_quiet) begin phase<=WAIT_CODEC; request_scratch<=0; end
            WAIT_CODEC: if(!memory_granted) phase<=CODEC_PHASE;
            default: begin phase<=CODEC_PHASE; request_scratch<=0; end
        endcase
    end

    logic codec_s_valid, codec_s_last, codec_s_ready, codec_core_ready;
    logic [7:0] codec_s_data, codec_byte_data, codec_status;
    logic codec_byte_valid, codec_byte_last, codec_byte_ready, codec_done_valid, codec_done_ready;
    logic codec_busy, codec_bus_idle;
    logic core_byte_valid, core_byte_last, core_byte_ready, core_done_valid, core_done_ready;
    logic [7:0] core_byte_data, core_status;
    wire pio_output_allowed=pio_active && !pio_aborting && !pio_flush;
    wire stage_input_allowed=stage_owner && !memory_closed_to_codec && !stage_entry_flush;
    wire core_s_valid=stage_owner ? codec_s_valid && stage_input_allowed : pio_s_valid && pio_allowed;
    wire core_s_last=stage_owner ? codec_s_last : pio_s_last;
    wire [7:0] core_s_data=stage_owner ? codec_s_data : pio_s_data;
    assign codec_s_ready=codec_core_ready && stage_input_allowed;
    assign pio_s_ready=codec_core_ready && pio_allowed;
    assign codec_byte_valid=stage_owner && core_byte_valid;
    assign codec_byte_last=codec_byte_valid && core_byte_last;
    assign codec_byte_data=core_byte_data;
    assign codec_done_valid=stage_owner && core_done_valid;
    assign codec_status=core_status;
    assign pio_byte_valid=pio_output_allowed && core_byte_valid;
    assign pio_byte_last=pio_byte_valid && core_byte_last;
    assign pio_byte_data=core_byte_data;
    assign pio_done_valid=pio_output_allowed && core_done_valid;
    assign pio_done_status=core_status;
    assign core_byte_ready=stage_owner ? codec_byte_ready : pio_output_allowed && pio_byte_ready;
    assign core_done_ready=stage_owner ? codec_done_ready : pio_output_allowed && pio_done_ready;
    assign codec_quiet=!codec_rst && codec_bus_idle && !codec_busy;

    logic scratch_read_debt, scratch_aw_debt, scratch_w_debt;
    wire scratch_new_ar=scratch_request.ar.valid && scratch_response.arready;
    wire scratch_new_aw=scratch_request.aw.valid && scratch_response.awready;
    wire scratch_new_w=scratch_request.wvalid && scratch_response.wready;
    wire scratch_finish_r=scratch_response.rvalid && scratch_request.rready && scratch_response.rlast;
    wire scratch_finish_b=scratch_response.bvalid && scratch_request.bready;
    wire scratch_request_pending=scratch_request.ar.valid || scratch_request.aw.valid || scratch_request.wvalid;
    assign scratch_quiet=!codec_rst && !scratch_request_pending &&
                         !scratch_read_debt && !scratch_aw_debt && !scratch_w_debt;
    // The outer DMA owner waits for both inner clients, including an AU
    // before its first AXI beat and an unreturned scratch grant.
    assign backend_idle=codec_quiet && scratch_quiet && !memory_closed_to_codec &&
                        !memory_granted && !stage_owner && !pio_active && !pio_aborting && !pio_switch;

    always_ff @(posedge clk) begin
        if(codec_rst) begin
            codec_busy<=0;
            backend_quiesced<=0;
            scratch_read_debt<=0;
            scratch_aw_debt<=0;
            scratch_w_debt<=0;
            codec_ack<=0;
            scratch_ack<=0;
        end else begin
            // The surface may be idle before decode begins issuing AXI. An
            // accepted AU still owns it until its terminal or a drained flush.
            if((core_done_valid && core_done_ready) || (codec_flush && codec_bus_idle)) codec_busy<=0;
            else if(core_s_valid && codec_core_ready) codec_busy<=1;
            if(scratch_finish_r) scratch_read_debt<=0;
            else if(scratch_new_ar) scratch_read_debt<=1;
            if(scratch_finish_b) begin scratch_aw_debt<=0; scratch_w_debt<=0; end
            else begin
                if(scratch_new_aw) scratch_aw_debt<=1;
                if(scratch_new_w) scratch_w_debt<=1;
            end
            backend_quiesced<=backend_quiesce && backend_idle;
            codec_ack<=codec_stop && codec_quiet;
            scratch_ack<=scratch_stop && !borrow_memory && scratch_quiet;
        end
    end

    always_ff @(posedge memory_clk) begin
        if(memory_rst) begin codec_stop_registered<=1; scratch_stop_registered<=1; end
        else begin codec_stop_registered<=codec_stop_mem; scratch_stop_registered<=scratch_stop_mem; end
    end
    altera_std_synchronizer_nocut #(.depth(3)) request_cross (
        .clk(memory_clk),.reset_n(!memory_rst),.din(request_scratch),.dout(request_mem));
    altera_std_synchronizer_nocut #(.depth(3)) grant_cross (
        .clk,.reset_n(!codec_rst),.din(scratch_owner),.dout(memory_granted));
    altera_std_synchronizer_nocut #(.depth(3)) ready_cross (
        .clk,.reset_n(!codec_rst),.din(memory_ready),.dout(memory_ready_codec));
    altera_std_synchronizer_nocut #(.depth(3)) codec_stop_cross (
        .clk,.reset_n(!codec_rst),.din(codec_stop_registered),.dout(codec_stop));
    altera_std_synchronizer_nocut #(.depth(3)) scratch_stop_cross (
        .clk,.reset_n(!codec_rst),.din(scratch_stop_registered),.dout(scratch_stop));
    altera_std_synchronizer_nocut #(.depth(3)) codec_ack_cross (
        .clk(memory_clk),.reset_n(!memory_rst),.din(codec_ack),.dout(codec_ack_mem));
    altera_std_synchronizer_nocut #(.depth(3)) scratch_ack_cross (
        .clk(memory_clk),.reset_n(!memory_rst),.din(scratch_ack),.dout(scratch_ack_mem));

    wire memory_request_idle=!(memory_request.ar.valid || memory_request.aw.valid || memory_request.wvalid);
    bank2b_axi_owner owner (
        .memory_clk,.memory_reset(memory_rst),.request_dma(request_mem),
        .codec_quiesced(codec_ack_mem && memory_request_idle),.dma_quiesced(scratch_ack_mem && memory_request_idle),
        .codec_quiesce(codec_stop_mem),.dma_quiesce(scratch_stop_mem),.dma_active(scratch_owner),
        .codec_request,.codec_response,.dma_request(scratch_mem_request),.dma_response(scratch_mem_response),
        .memory_request,.memory_response
    );

    logic scratch_arready, scratch_awready, scratch_wready;
    assign scratch_response.arready=memory_granted && scratch_arready;
    assign scratch_response.awready=memory_granted && scratch_awready;
    assign scratch_response.wready=memory_granted && scratch_wready;
    assign {scratch_mem_request.ar.id,scratch_mem_request.ar.size,scratch_mem_request.ar.burst,
            scratch_mem_request.ar.lock,scratch_mem_request.ar.qos,scratch_mem_request.ar.prot,
            scratch_mem_request.ar.user_bits}={7'd0,3'd5,2'b01,22'd0};
    assign {scratch_mem_request.aw.id,scratch_mem_request.aw.len,scratch_mem_request.aw.size,scratch_mem_request.aw.burst,
            scratch_mem_request.aw.lock,scratch_mem_request.aw.qos,scratch_mem_request.aw.prot,
            scratch_mem_request.aw.user_bits}={7'd0,8'd0,3'd5,2'b01,22'd0};
    assign scratch_mem_request.wlast=1;

    surface_axi_clock_bridge scratch_bridge (
        .codec_clk(clk),.codec_rst,.memory_clk,.memory_rst,
        .c_arvalid(scratch_request.ar.valid && memory_granted),.c_arready(scratch_arready),
        .c_araddr(scratch_request.ar.addr),.c_arlen(scratch_request.ar.len),
        .c_rvalid(scratch_response.rvalid),.c_rlast(scratch_response.rlast),.c_rready(scratch_request.rready),
        .c_rresp(scratch_response.rresp),.c_rid(scratch_response.rid),.c_rdata(scratch_response.rdata),
        .c_awvalid(scratch_request.aw.valid && memory_granted),.c_awready(scratch_awready),.c_awaddr(scratch_request.aw.addr),
        .c_wvalid(scratch_request.wvalid && memory_granted),.c_wready(scratch_wready),.c_wdata(scratch_request.wdata),
        .c_wstrb(scratch_request.wstrb),
        .c_bvalid(scratch_response.bvalid),.c_bready(scratch_request.bready),.c_bresp(scratch_response.bresp),
        .c_bid(scratch_response.bid),
        .arvalid(scratch_mem_request.ar.valid),.arready(scratch_mem_response.arready),.araddr(scratch_mem_request.ar.addr),
        .arlen(scratch_mem_request.ar.len),
        .rvalid(scratch_mem_response.rvalid),.rlast(scratch_mem_response.rlast),.rready(scratch_mem_request.rready),
        .rresp(scratch_mem_response.rresp),.rid(scratch_mem_response.rid),.rdata(scratch_mem_response.rdata),
        .awvalid(scratch_mem_request.aw.valid),.awready(scratch_mem_response.awready),.awaddr(scratch_mem_request.aw.addr),
        .wvalid(scratch_mem_request.wvalid),.wready(scratch_mem_response.wready),.wdata(scratch_mem_request.wdata),
        .wstrb(scratch_mem_request.wstrb),.bvalid(scratch_mem_response.bvalid),.bready(scratch_mem_request.bready),
        .bresp(scratch_mem_response.bresp),.bid(scratch_mem_response.bid)
    );

    wire [43:0][31:0] decoder_au_csr;
    p8_decoder_au_trace p8_scratch_reads (
        .clk, .rst(codec_rst), .begin_au(stage_admit), .end_au(stage_done_valid), .input_offset, .input_bytes,
        .ar_take(scratch_request.ar.valid && scratch_response.arready), .ar_address(scratch_request.ar.addr),
        .ar_len(scratch_request.ar.len), .r_take(scratch_response.rvalid && scratch_request.rready),
        .r_data(scratch_response.rdata), .r_meta({scratch_response.rid, scratch_response.rresp, scratch_response.rlast}),
        .status(done_status), .csr(decoder_au_csr)
    );
    hawkeye_ingress_trace_jtag #(.INSTANCE(22), .WORDS(44)) reads_diag (.clk, .rst(codec_rst), .csr(decoder_au_csr));

    codec_ddr_packet_stager stager (
        .rst(codec_rst),.flush(flush && stage_owner),.command_valid(stage_admit),
        .command_ready(stager_ready),.done_valid(stage_done_valid),.codec_flush(stage_codec_flush),
        .memory_request(scratch_request),.memory_response(scratch_response),.*
    );

    uhd_ddr_transcode_dualclock encode (
        .clk,.memory_clk,.rst,.flush(codec_flush),.memory_ready,
        .s_valid(core_s_valid),.s_last(core_s_last),.s_data(core_s_data),
        .s_ready(codec_core_ready),.byte_valid(core_byte_valid),.byte_last(core_byte_last),
        .byte_data(core_byte_data),.byte_ready(core_byte_ready),.done_valid(core_done_valid),
        .done_ready(core_done_ready),.status(core_status),.recon_sb(9'd0),.recon_y(),.recon_u(),.recon_v(),
        .decoded_fire,.scaled_fire(),.decoded_addr(),.decoded_pixels,.scaled_pixel(),
        .observed_ref_fire,.observed_ref_wait,.observed_write_wait,.observed_ref_sample,
        .reference_valid,.committed_bank,.recovery_required,.bus_idle(codec_bus_idle),
        .writes_accepted,.reads_returned,.writes_retired,.commits,
        .arvalid(codec_request.ar.valid),.arready(codec_response.arready),.araddr(codec_request.ar.addr),.arid(codec_request.ar.id),
        .arlen(codec_request.ar.len),.arsize(codec_request.ar.size),.arburst(codec_request.ar.burst),.arlock(codec_request.ar.lock),
        .arqos(codec_request.ar.qos),.arprot(codec_request.ar.prot),.aruser(codec_request.ar.user_bits),
        .rvalid(codec_response.rvalid),.rlast(codec_response.rlast),.rready(codec_request.rready),
        .rresp(codec_response.rresp),.rid(codec_response.rid),.rdata(codec_response.rdata),
        .awvalid(codec_request.aw.valid),.awready(codec_response.awready),.awaddr(codec_request.aw.addr),.awid(codec_request.aw.id),
        .awlen(codec_request.aw.len),.awsize(codec_request.aw.size),.awburst(codec_request.aw.burst),.awlock(codec_request.aw.lock),
        .awqos(codec_request.aw.qos),.awprot(codec_request.aw.prot),.awuser(codec_request.aw.user_bits),
        .wvalid(codec_request.wvalid),.wready(codec_response.wready),.wdata(codec_request.wdata),.wstrb(codec_request.wstrb),
        .wlast(codec_request.wlast),.bvalid(codec_response.bvalid),.bready(codec_request.bready),
        .bresp(codec_response.bresp),.bid(codec_response.bid)
    );

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff(codec_rst) scratch_finish_r |-> scratch_read_debt);
    assert property (@(posedge clk) disable iff(codec_rst) scratch_finish_b |-> scratch_aw_debt && scratch_w_debt);
    assert property (@(posedge clk) disable iff(codec_rst) core_s_valid && codec_core_ready |-> !memory_granted);
    assert property (@(posedge clk) disable iff(codec_rst) !(stage_owner && pio_active));
    assert property (@(posedge clk) disable iff(codec_rst) pio_active |-> stage_backend_idle);
`endif
endmodule
