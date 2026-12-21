// One acknowledged H2D terminal authorizes one exact decoder descriptor.
// In dual-packet mode the other slot can upload while the backend decodes.
module p4v2_prores_concurrent_h2d (
    input logic pld_clk, gts_credit_valid, gts_tx_ready, gts_rx_valid, gts_rx_last,
    input logic [18:0] gts_credit_data,
    input logic [127:0] gts_rx_data,
    input logic [15:0] gts_rx_keep,
    output logic gts_tx_valid, gts_tx_last, gts_rx_ready,
    output logic [127:0] gts_tx_data,
    output logic [15:0] gts_tx_keep,
    output logic [15:0] debug_state,
    input logic clk, memory_clk, rst, memory_ready,
    input logic backend_ready, upload_window_ready, dual_packet, backend_recovery, d2h_recovery_required,
    input logic cmd_valid, cmd_slot,
    input logic [23:0] cmd_bytes, cmd_output_offset,
    input logic [31:0] cmd_lease,
    output logic cmd_ready, admit, seal_valid,
    output logic [23:0] seal_bytes,
    output logic [31:0] seal_lease,
    input logic h2d_submit_valid,
    output logic h2d_submit_ready, h2d_recovery_required,
    output logic h2d_done_valid, h2d_done_slot,
    output logic [23:0] h2d_done_bytes,
    output logic [31:0] h2d_done_lease,
    output logic [7:0] h2d_done_status,
    input logic h2d_done_ready,
    input logic h2d_data_valid, h2d_data_last,
    input logic [255:0] h2d_data,
    input logic [31:0] h2d_data_strb,
    output logic h2d_data_ready,
    input p4v2_bank2b_axi::request_t shared_request,
    output p4v2_bank2b_axi::response_t shared_response,
    output p4v2_bank2b_axi::request_t memory_request,
    input p4v2_bank2b_axi::response_t memory_response
);
    typedef struct packed {
        logic slot, dual_packet;
        logic [31:0] lease;
        logic [23:0] bytes, output_offset;
    } descriptor_t;
    typedef struct packed {
        descriptor_t descriptor;
        logic [23:0] retired_bytes;
        logic [7:0] status;
    } receipt_t;
    descriptor_t incoming, reserved, mem_descriptor;
    receipt_t host_receipt, memory_receipt;
    logic codec_rst, memory_rst, codec_port_fault, port_fault, bank_was_ready;
    logic can_submit, reserve, host_result, mem_start, mem_ready, mem_result, mem_result_ready;
    logic active, awaiting_admit, matching, valid_range, terminal, host_fault;
    logic [31:0] last_generation[2];

    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) codec_reset(.clk,.reset_in(rst),.reset_out(codec_rst));
    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) memory_reset(.clk(memory_clk),.reset_in(rst),.reset_out(memory_rst));
    p4v2_packet_cdc_sync sync_fault(.clk,.rst(codec_rst),.async_bit(port_fault),.synced_bit(codec_port_fault));

    assign incoming = {cmd_slot,dual_packet,cmd_lease,cmd_bytes,cmd_output_offset};
    // The inner ready bypasses packet ownership for a malformed output range.
    // Only evaluate it for the same valid descriptor that will be launched.
    assign valid_range = cmd_bytes >= 24'd36 && cmd_bytes <= (dual_packet ? 24'h3fff80 : 24'h800000) &&
                         cmd_output_offset[4:0] == 0 &&
                         cmd_output_offset >= (cmd_slot ? 24'hf40000 : 24'hb40000) &&
                         {1'b0,cmd_output_offset} + 25'h10000 <= (cmd_slot ? 25'h1000000 : 25'hc00000);
    assign h2d_recovery_required = !codec_rst && (host_fault || codec_port_fault);
    assign h2d_submit_ready = !codec_rst && !active && !awaiting_admit && can_submit &&
                              (dual_packet ? upload_window_ready : backend_ready) &&
                              !backend_recovery && !d2h_recovery_required && !h2d_recovery_required &&
                              valid_range && cmd_lease > last_generation[cmd_slot];
    assign reserve = h2d_submit_valid && h2d_submit_ready;
    assign matching = active && host_receipt.descriptor == reserved;
    assign h2d_done_valid = !codec_rst && host_result;
    assign h2d_done_slot = reserved.slot;
    assign h2d_done_lease = reserved.lease;
    assign h2d_done_status = !matching ? 8'he5 :
                             host_receipt.status != 0 ? host_receipt.status :
                             (codec_port_fault || backend_recovery || d2h_recovery_required ||
                              host_receipt.retired_bytes != reserved.bytes) ? 8'he5 : 8'd0;
    assign h2d_done_bytes = h2d_done_status == 0 ? host_receipt.retired_bytes : 24'd0;
    assign terminal = h2d_done_valid && h2d_done_ready;
    assign cmd_ready = !codec_rst && backend_ready && awaiting_admit && !h2d_recovery_required &&
                       !backend_recovery && !d2h_recovery_required && seal_valid &&
                       seal_lease == cmd_lease && seal_bytes == cmd_bytes && incoming == reserved;
    assign admit = cmd_valid && cmd_ready;

    always_ff @(posedge clk) begin
        if (codec_rst) begin
            active <= 0;
            awaiting_admit <= 0;
            host_fault <= 0;
            reserved <= '0;
            last_generation[0] <= 0;
            last_generation[1] <= 0;
        end else begin
            if (reserve) begin
                active <= 1;
                reserved <= incoming;
                last_generation[cmd_slot] <= cmd_lease;
            end
            if (terminal) begin
                active <= 0;
                if (h2d_done_status != 0) host_fault <= 1;
                else awaiting_admit <= 1;
            end
            if (admit) awaiting_admit <= 0;
        end
    end

    // The isolated generation is used as both session and sequence of the
    // existing H2D seal. Slot and egress offset remain in the immutable local
    // descriptor. The sink acknowledgement represents the host DMA fence.
    p4v2_staged_prores_ingress_seal seal (
        .clk,.rst(codec_rst),.registered_session(1'b1),
        .active_session(reserve ? cmd_lease : reserved.lease),
        .dma_submit(reserve),.dma_to_host(1'b0),.dual_packet,
        .dma_ddr_offset(dual_packet && cmd_slot ? 24'h400000 : 24'd0),
        .dma_input_bytes({1'b0,cmd_bytes}),.dma_sequence(cmd_lease),.dma_session(cmd_lease),
        .dma_done(terminal),.dma_status(h2d_done_status == 0 ? 3'd0 : 3'd1),
        .dma_done_bytes({1'b0,h2d_done_bytes}),.dma_done_sequence(h2d_done_lease),
        .dma_done_session(h2d_done_lease),.seal_valid,.seal_bytes,.seal_session(seal_lease),.seal_consume(admit)
    );

    p4v2_packet_cdc #(.CMD_BITS($bits(descriptor_t)),.COMPLETION_BITS($bits(receipt_t))) handoff (
        .host_clk(clk),.codec_clk(pld_clk),.flush_async(rst),.host_active(),.codec_active(),
        .host_submit_valid(reserve),.host_submit_ready(can_submit),.host_submit_data(incoming),
        .codec_submit_valid(mem_start),.codec_submit_ready(mem_ready),.codec_submit_data(mem_descriptor),
        .codec_done_valid(mem_result),.codec_done_ready(mem_result_ready),.codec_done_data(memory_receipt),
        .host_done_valid(host_result),.host_done_ready(h2d_done_ready),.host_done_data(host_receipt)
    );

    localparam logic [6:0] UPLOAD_ID = 7'd5;
    logic get_b, b_has_owner, upload_issued;
    logic locked, held_upload, prefer_upload, use_upload, aw_sent, w_sent, aw_fire, w_fire, pair_sent;
    logic codec_aw_fire, hd_issued, egress_issued, hd_b, egress_b;
    logic [3:0] hd_b_debt;
    logic [2:0] egress_b_debt, upload_b_debt;
    logic [6:0] codec_pair_id;

    assign h2d_data_ready = 1'b0;
    // The existing codec-domain reservation mailbox carries the complete
    // logical descriptor to PLD. The aligned requester derives its physical
    // extent from that captured logical length before touching the packet slot.
    localparam logic [31:0] Session = 32'h53455331;
    descriptor_t host_descriptor;
    logic host_pending, host_memory_ready;
    logic native_cmd_ready, native_done, native_done_error, native_quarantined;
    logic native_sealed, native_stage_ready, native_consume, native_success;
    logic [23:0] native_logical;
    logic [24:0] native_padded;
    logic [31:0] native_session, native_generation;
    logic [2:0] native_status;
    logic native_awvalid, native_awready, native_wvalid, native_wready;
    logic native_wlast, native_bvalid, native_bready;
    logic [32:0] native_awaddr;
    logic [6:0] native_awid;
    logic [7:0] native_awlen;
    logic [2:0] native_awsize;
    logic [1:0] native_awburst;
    logic [255:0] native_wdata;
    logic [31:0] native_wstrb;

    wire [24:0] transfer_bytes = ({1'b0, mem_descriptor.bytes} + 25'd127) & 25'h1ffff80;
    wire [24:0] expected_padded = ({1'b0, host_descriptor.bytes} + 25'd127) & 25'h1ffff80;
    assign native_success = !native_done_error && native_sealed &&
                            native_session == Session && native_generation == host_descriptor.lease &&
                            native_logical == host_descriptor.bytes && native_padded == expected_padded;
    assign mem_ready = !host_pending && native_cmd_ready;
    assign mem_result = host_pending && native_done;
    assign native_consume = mem_result && mem_result_ready && native_success;
    assign memory_receipt = {host_descriptor, native_success ? native_logical : 24'd0,
                             native_success ? 8'd0 : {5'b11100, native_status}};

    p4v2_packet_cdc_sync native_ready_sync (
        .clk(pld_clk), .rst, .async_bit(memory_ready), .synced_bit(host_memory_ready)
    );
    always_ff @(posedge pld_clk) begin
        if (rst) begin
            host_pending <= 0;
            host_descriptor <= '0;
        end else begin
            if (mem_start && mem_ready) begin
                host_pending <= 1;
                host_descriptor <= mem_descriptor;
            end
            if (mem_result && mem_result_ready) host_pending <= 0;
        end
    end

    // The codec grants only an unowned slot before sending this mailbox.
    // The prior native receipt has been consumed before a new command. Its
    // PLD seal can retire independently of the codec's slot ownership.
    p4v2_prores_aligned_ingress native_upload (
        .clk(pld_clk), .memory_clk, .rst, .host_abort(1'b0), .permitted(host_memory_ready),
        .requester_id(16'h0100), .credit_valid(gts_credit_valid), .credit_data(gts_credit_data),
        .session_valid(1'b1), .active_session(Session),
        .command_valid(mem_start && !host_pending), .command_ready(native_cmd_ready),
        .command_session(Session), .command_generation(mem_descriptor.lease),
        .command_host_address(64'h500020000), .command_host_capacity(32'(transfer_bytes)),
        .dual_packet(mem_descriptor.dual_packet),
        .command_ddr_offset(mem_descriptor.dual_packet && mem_descriptor.slot ? 24'h400000 : 24'd0),
        .command_logical_bytes(mem_descriptor.bytes), .command_bytes(transfer_bytes),
        .done_valid(native_done), .done_error(native_done_error), .quarantined(native_quarantined),
        .done_ready(mem_result_ready && host_pending), .done_status(native_status),
        .seal_valid(native_sealed), .seal_logical_bytes(native_logical), .seal_transfer_bytes(native_padded),
        .seal_session(native_session), .seal_generation(native_generation),
        .stage_valid(native_consume), .stage_ready(native_stage_ready),
        .stage_bytes(host_descriptor.bytes), .stage_session(Session), .stage_generation(host_descriptor.lease),
        .decoder_valid(), .decoder_ready(1'b1), .decoder_bytes(),
        .decoder_release(mem_start && !host_pending), .release_session(Session),
        .release_generation(host_descriptor.lease),
        .tx_valid(gts_tx_valid), .tx_last(gts_tx_last), .tx_ready(gts_tx_ready),
        .tx_data(gts_tx_data), .tx_keep(gts_tx_keep),
        .rx_valid(gts_rx_valid), .rx_last(gts_rx_last), .rx_ready(gts_rx_ready),
        .rx_data(gts_rx_data), .rx_keep(gts_rx_keep),
        .session_reset(), .idle(), .faulted(), .store_valid(), .store_ready(), .store_retired(),
        .store_error(), .store_address(), .store_data(),
        .awvalid(native_awvalid), .awready(native_awready), .awaddr(native_awaddr), .awid(native_awid),
        .awlen(native_awlen), .awsize(native_awsize), .awburst(native_awburst),
        .wvalid(native_wvalid), .wready(native_wready), .wdata(native_wdata), .wstrb(native_wstrb),
        .wlast(native_wlast), .bvalid(native_bvalid), .bready(native_bready),
        .bid(memory_response.bid), .bresp(memory_response.bresp)
    );

`ifndef SYNTHESIS
    assert property (@(posedge pld_clk) disable iff (rst) native_consume |-> native_stage_ready);
    assert property (@(posedge memory_clk) disable iff (memory_rst) upload_b_debt <= 4);
`endif

    // Both AW and W retain the same owner until the whole one-beat pair has
    // been accepted. B has its own routed ledger for each physical writer.
    assign use_upload = locked ? held_upload :
                         (native_awvalid || native_wvalid) && (!(shared_request.aw.valid || shared_request.wvalid) || prefer_upload);
    assign b_has_owner = memory_response.bid == UPLOAD_ID ? upload_b_debt != 0 :
                         memory_response.bid == 0 ? hd_b_debt != 0 :
                         memory_response.bid == 3 && egress_b_debt != 0;
    always_comb begin
        memory_request = shared_request;
        shared_response = memory_response;
        if (use_upload) begin
            memory_request.aw = {native_awvalid,native_awaddr,native_awid,native_awlen,
                                 native_awsize,native_awburst,1'b0,4'd0,3'd0,14'd0};
            memory_request.wvalid = native_wvalid;
            memory_request.wlast = native_wlast;
            memory_request.wdata = native_wdata;
            memory_request.wstrb = native_wstrb;
        end
        memory_request.aw.valid = memory_request.aw.valid && !aw_sent;
        memory_request.wvalid = memory_request.wvalid && !w_sent;
        shared_response.awready = !use_upload && !aw_sent && memory_response.awready;
        shared_response.wready = !use_upload && !w_sent && memory_response.wready;
        shared_response.bvalid = memory_response.bvalid && b_has_owner && memory_response.bid != UPLOAD_ID;
        memory_request.bready = b_has_owner && (memory_response.bid == UPLOAD_ID ? native_bready : shared_request.bready);
        if (memory_rst) begin
            memory_request = '0;
            shared_response = '0;
        end
    end
    assign native_awready = !memory_rst && use_upload && !aw_sent && memory_response.awready;
    assign native_wready = !memory_rst && use_upload && !w_sent && memory_response.wready;
    assign native_bvalid = !memory_rst && memory_response.bvalid && b_has_owner && memory_response.bid == UPLOAD_ID;
    assign aw_fire = memory_request.aw.valid && memory_response.awready;
    assign w_fire = memory_request.wvalid && memory_response.wready;
    assign pair_sent = (aw_sent || aw_fire) && (w_sent || w_fire);
    assign upload_issued = pair_sent && use_upload;
    assign codec_aw_fire = aw_fire && !use_upload;
    assign hd_issued = pair_sent && !use_upload && (aw_sent ? codec_pair_id : memory_request.aw.id) == 0;
    assign egress_issued = pair_sent && !use_upload && (aw_sent ? codec_pair_id : memory_request.aw.id) == 3;
    assign debug_state = {3'd0,port_fault,mem_result_ready,native_sealed,native_quarantined,
                          native_done,mem_result,native_cmd_ready,mem_start,host_pending,awaiting_admit,
                          active,backend_ready,can_submit};
    assign get_b = memory_request.bready && memory_response.bvalid && memory_response.bid == UPLOAD_ID;
    assign hd_b = memory_request.bready && memory_response.bvalid && memory_response.bid == 0;
    assign egress_b = memory_request.bready && memory_response.bvalid && memory_response.bid == 3;

    always_ff @(posedge memory_clk) begin
        if (memory_rst) begin
            locked <= 0;
            aw_sent <= 0;
            w_sent <= 0;
            prefer_upload <= 0;
            port_fault <= 0;
            bank_was_ready <= 0;
            hd_b_debt <= 0;
            egress_b_debt <= 0;
            upload_b_debt <= 0;
        end else begin
            if (memory_ready) bank_was_ready <= 1;
            if ((bank_was_ready && !memory_ready) || (memory_response.bvalid && !b_has_owner) ||
                (codec_aw_fire && !(memory_request.aw.id inside {7'd0,7'd3}))) port_fault <= 1;
            if (codec_aw_fire) codec_pair_id <= memory_request.aw.id;
            case ({hd_issued,hd_b})
                2'b10: hd_b_debt <= hd_b_debt + 1'b1;
                2'b01: hd_b_debt <= hd_b_debt - 1'b1;
                default: ;
            endcase
            case ({egress_issued,egress_b})
                2'b10: egress_b_debt <= egress_b_debt + 1'b1;
                2'b01: egress_b_debt <= egress_b_debt - 1'b1;
                default: ;
            endcase
            case ({upload_issued,get_b})
                2'b10: upload_b_debt <= upload_b_debt + 1'b1;
                2'b01: upload_b_debt <= upload_b_debt - 1'b1;
                default: ;
            endcase
            if (pair_sent) begin
                locked <= 0;
                prefer_upload <= !use_upload;
                aw_sent <= 0;
                w_sent <= 0;
            end else if (memory_request.aw.valid || memory_request.wvalid) begin
                locked <= 1;
                held_upload <= use_upload;
                if (aw_fire) aw_sent <= 1;
                if (w_fire) w_sent <= 1;
            end
        end
    end

endmodule
