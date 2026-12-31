// Opt-in two-slot codec transport with the native packet engines.
module p4_v2_payload_transport import p4_three_slot_lease_pkg::*; #(
    parameter bit PRIVATE_THREE_SLOT = 1'b0,
    parameter int MEMORY_BANKS = 2,
    parameter bit RX_PAYLOAD_CAPTURED = 1'b0,
    parameter bit REGISTER_RID_MATCH = 1'b0
) (
    input logic core_clk, control_clk, reset_n, link_ready, bus_master, config_valid,
    input logic [1:0] memory_clk, memory_reset_n, bridge_idle,
    input logic [15:0] requester_id, requester_id_next,
    input logic [11:0] bar_address,
    input logic bar_write,
    input logic [31:0] bar_writedata,
    output logic [31:0] bar_readdata,
    output logic [1:0][31:0] bar_read_sources,
    output logic [1:0] bar_read_select,
    output logic bar_selected, bulk_busy,
    input logic legacy_idle, legacy_valid, legacy_sop, legacy_eop,
    input logic [1:0] legacy_empty,
    input logic [255:0] legacy_tlp,
    output logic legacy_issue,
    input logic rx_valid, rx_sop, rx_eop, rx_error,
    input logic [255:0] rx_tlp,
    input logic hip_tx_ready,
    output logic hip_tx_valid, hip_tx_sop, hip_tx_eop,
    output logic [1:0] hip_tx_empty,
    output logic [255:0] hip_tx_tlp,
    input logic acquire_enable, isolated,
    input logic [1:0] active_banks, lease_valid,
    input logic [3:0] input_slot_free,
    input logic [31:0] control_persona_epoch,
    input logic [1:0][31:0] control_stream_epoch,
    input logic [1:0][31:0] lease_length,
    input logic [1:0][$bits(hawkeye_frame_pkg::frame_tag_t)-1:0] lease_tag,
    input logic host_release, host_release_bank,
    input hawkeye_frame_pkg::frame_tag_t host_release_tag,
    output logic host_release_accepted, upload_publish,
    output logic [1:0] upload_publish_target, capture_claim,
    output logic [31:0] upload_publish_bytes,
    output logic [3:0] input_tainted, dma_slot_block,
    output logic control_idle, core_idle,
    output logic [1:0] base_bridge_idle, base_read_buffer_empty,
    input hawkeye_mem_pkg::mem_request_t base_request [2],
    output hawkeye_mem_pkg::mem_response_t base_response [2],
    output hawkeye_mem_pkg::mem_request_t bridge_request [2],
    input hawkeye_mem_pkg::mem_response_t bridge_response [2]
,
    input logic private_memory_ready,
    output logic private_bank_admit,private_bank_core_admit,private_bank_quarantined,
    input logic private_full_dword,
    input logic [2:0][31:0] private_active_epochs,
    input logic [1:0] private_reserve_stream,
    input logic [31:0] private_reserve_epoch, private_reserve_sequence,
    input logic private_reserve_valid,
    input owner_t private_reserve_owner,
    input logic [31:0] private_packet_length,
    output logic private_reserve_ready,
    input logic private_upload_valid,
    input owner_t private_upload_owner,
    input logic [63:0] private_upload_base,
    input logic [31:0] private_upload_span,
    output logic private_upload_ready, private_upload_rejected,
    input logic private_codec_valid, private_codec_ready,
    input owner_t private_codec_owner,
    output logic private_codec_submit,
    output logic [63:0] private_packet, private_scratch_y, private_scratch_uv, private_output,
    output logic [31:0] private_codec_length,
    input logic private_fence_valid, private_fence_ok,
    input owner_t private_fence_owner,
    input logic [31:0] private_fence_bytes,
    output logic private_fence_accepted,
    input logic private_marker_valid, private_release_valid,
    input owner_t private_marker_owner, private_release_owner,
    output logic private_marker_accepted, private_release_accepted,
    output logic [2:0] private_occupied, private_canceled,
    output logic private_upload_debt, private_copy_debt,
    output logic private_copy_taken,
    output owner_t private_copy_owner,
    output logic [63:0] private_copy_host_base,
    output logic [27:0] private_copy_marker_lines,
    output logic [31:0] private_copy_cookie
);
    if (!PRIVATE_THREE_SLOT) begin : legacy_two_slot
        hawkeye_payload_transport #(.MEMORY_BANKS(MEMORY_BANKS),.RX_PAYLOAD_CAPTURED(RX_PAYLOAD_CAPTURED),
                                           .REGISTER_RID_MATCH(REGISTER_RID_MATCH)) unchanged (.*);
        assign {private_copy_taken,private_copy_owner,private_copy_host_base,private_copy_marker_lines,private_copy_cookie}='0;
        assign private_reserve_ready=0;
        assign {private_bank_admit,private_bank_core_admit,private_bank_quarantined}=0;
        assign private_upload_ready=0;
        assign private_upload_rejected=0;
        assign private_codec_submit=0;
        assign {private_packet,private_scratch_y,private_scratch_uv,private_output,private_codec_length}='0;
        assign private_fence_accepted=0;
        assign private_marker_accepted=0;
        assign private_release_accepted=0;
        assign {private_occupied,private_canceled,private_upload_debt,private_copy_debt}='0;
    end else begin : shared_three_slot
        import hawkeye_mem_pkg::*;
        logic upload_valid,upload_grant,upload_claim,download_valid,copy_grant,copy_claim;
        logic [1:0] upload_slot,copy_slot;
        logic [31:0] upload_length,copy_length;
        logic [27:0] copy_marker_lines;
        owner_t upload_notice,copy_notice,download_owner;
        logic upload_done,upload_done_ready,upload_drained,upload_retire_accepted;
        logic copy_done,copy_done_ready,copy_drained,copy_retire_accepted;
        logic [2:0] upload_status,copy_status;
        logic codec_take,codec_taken;
        logic native_read_valid,native_read_offer,native_read_issue,native_write_valid,native_write_offer,native_write_issue;
        logic native_write_sop,native_write_eop;
        logic [1:0] native_write_empty;
        logic [255:0] native_read_tlp,native_write_tlp;
        logic bank_idle,bank_fault,base_read_empty,private_select,private_aligned;
        logic [31:0] descriptor_read;
        logic [5:0] descriptor_word;
        logic upload_cmd_valid,upload_cmd_ready,copy_cmd_valid,copy_cmd_ready;
        owner_t upload_cmd_owner,copy_cmd_owner;
        logic [63:0] upload_cmd_base,copy_cmd_base;
        logic [31:0] upload_cmd_span,upload_cmd_length,copy_cmd_span,copy_cmd_marker,copy_cmd_length;
        logic [27:0] copy_cmd_marker_lines;
        logic upload_quarantine,copy_quarantine;
        logic rx_sample_valid,rx_sample_enabled,rx_sample_sop,rx_sample_eop,rx_sample_error;
        logic [255:0] rx_sample_tlp;
        mem_request_t upload_mem_request;
        mem_response_t upload_mem_response;
        // Production already captures the HIP RX payload before this seam.
        always_ff @(posedge core_clk) begin
            rx_sample_valid<=rx_valid;
            rx_sample_enabled<=reset_n;
        end
        if (RX_PAYLOAD_CAPTURED) begin : shared_rx
            assign {rx_sample_sop,rx_sample_eop,rx_sample_error,rx_sample_tlp}={rx_sop,rx_eop,rx_error,rx_tlp};
        end else begin : captured_rx
            always_ff @(posedge core_clk)
                {rx_sample_sop,rx_sample_eop,rx_sample_error,rx_sample_tlp}<={rx_sop,rx_eop,rx_error,rx_tlp};
        end
        p4_copy_launch_notice copy_notice_stage (
            .clk(core_clk),.reset_n,.taken(copy_cmd_valid && copy_cmd_ready),
            .owner(copy_cmd_owner),.host_base(copy_cmd_base),.marker_lines(copy_cmd_marker_lines),
            .cookie(copy_cmd_marker),.reported(private_copy_taken),.reported_owner(private_copy_owner),
            .reported_host_base(private_copy_host_base),.reported_marker_lines(private_copy_marker_lines),
            .reported_cookie(private_copy_cookie)
        );
        // No fallback into the two-slot ABI while the alternative shell owns Bank A.
        assign {host_release_accepted,upload_publish,upload_publish_target,capture_claim,
                upload_publish_bytes,input_tainted,dma_slot_block}='0;
        assign control_idle=private_occupied==0 && !private_upload_debt && !private_copy_debt;
        assign bulk_busy=!control_idle;
        assign core_idle=!upload_cmd_valid&&!copy_cmd_valid&&!upload_quarantine&&!copy_quarantine;
        assign base_bridge_idle={bridge_idle[1],bridge_idle[0] && bank_idle};
        assign base_read_buffer_empty={1'b1,base_read_empty};
        assign bridge_request[1]='0;
        assign base_response[1]='0;
        assign bar_selected=private_select;
        assign bar_read_sources={32'd0,descriptor_read};
        assign bar_read_select={1'b0,private_select};

        private_bar_select select_window (
            .private_mode(1'b1),.bar_offset(bar_address),.bar_write,.legacy_read_data(32'd0),
            .private_read_data(descriptor_read),.private_select,.private_aligned,
            .legacy_c2h_enable(),.legacy_write(),.private_word(descriptor_word),.read_data(bar_readdata)
        );
        descriptor_window descriptor (
            .core_clk,.control_clk,.reset_n,.window_select(private_select),.write_valid(bar_write),
            .write_full(private_full_dword && private_aligned),.word_address(descriptor_word),
            .write_data(bar_writedata),.read_data(descriptor_read),.cmd_valid(copy_cmd_valid),
            .cmd_ready(copy_cmd_ready),.cmd_owner(copy_cmd_owner),.cmd_host_base(copy_cmd_base),
            .cmd_host_span(copy_cmd_span),.cmd_marker(copy_cmd_marker),.grant_length(copy_cmd_length),
            .grant_marker_lines(copy_cmd_marker_lines),.ledger_download_valid(download_valid),
            .ledger_download_owner(download_owner),.ledger_grant(copy_grant),.ledger_grant_slot(copy_slot),
            .ledger_grant_length(copy_length),.ledger_grant_marker_lines(copy_marker_lines),
            .ledger_claim_ready(copy_claim)
        );
        upload_admission upload_gate (
            .control_clk,.core_clk,.reset_n,.offer_valid(private_upload_valid),.offer_owner(private_upload_owner),
            .offer_base(private_upload_base),.offer_span(private_upload_span),.offer_ready(private_upload_ready),
            .offer_rejected(private_upload_rejected),.ledger_upload_valid(upload_valid),
            .ledger_upload_grant(upload_grant),.ledger_upload_slot(upload_slot),.ledger_upload_length(upload_length),
            .ledger_upload_claim(upload_claim),.cmd_valid(upload_cmd_valid),.cmd_ready(upload_cmd_ready),
            .cmd_owner(upload_cmd_owner),.cmd_base(upload_cmd_base),.cmd_span(upload_cmd_span),.cmd_length(upload_cmd_length),
            .ledger_terminal_taken(upload_done && upload_done_ready),.ledger_retire_accepted(upload_retire_accepted),
            .ledger_status(upload_status),.ledger_notice_owner(upload_notice),.codec_valid(private_codec_valid),
            .codec_ready(private_codec_ready),.codec_owner(private_codec_owner),.ledger_codec_take(codec_take),
            .ledger_codec_take_accepted(codec_taken),.codec_submit(private_codec_submit),.codec_packet(private_packet),
            .codec_scratch_y(private_scratch_y),.codec_scratch_uv(private_scratch_uv),.codec_output(private_output),
            .codec_length(private_codec_length)
        );
        p4_three_stream_lease owners (
            .active_stream_epoch(private_active_epochs),.reserve_stream(private_reserve_stream),
            .reserve_stream_epoch(private_reserve_epoch),.reserve_stream_sequence(private_reserve_sequence),
            .clk(control_clk),.reset_n,.enable(private_bank_admit),
            .persona_epoch(control_persona_epoch),.stream_epoch(control_stream_epoch[0]),
            .reserve_valid(private_reserve_valid),.reserve_owner(private_reserve_owner),
            .reserve_input_length(private_packet_length),.reserve_ready(private_reserve_ready),
            .upload_valid,.upload_owner(private_upload_owner),.h2c_cmd_valid(),.h2c_slot_granted(upload_grant),
            .h2c_cmd_ready(upload_claim),.h2c_cmd_slot(upload_slot),.h2c_cmd_length(upload_length),
            .h2c_done_valid(upload_done && private_bank_admit),.h2c_status(upload_status),.h2c_done_ready(upload_done_ready),
            .h2c_retire_valid(upload_drained && private_bank_admit),.h2c_drained(upload_drained),.h2c_retire_owner(upload_notice),
            .h2c_retire_accepted(upload_retire_accepted),.codec_take_valid(codec_take),
            .codec_take_owner(private_codec_owner),.codec_take_accepted(codec_taken),.codec_fence_valid(private_fence_valid),
            .codec_fence_ok(private_fence_ok && private_bank_admit),.codec_fence_owner(private_fence_owner),
            .codec_output_length(private_fence_bytes),.codec_fence_accepted(private_fence_accepted),
            .download_valid,.download_owner,.c2h_cmd_valid(),.c2h_lease_granted(copy_grant),.c2h_cmd_ready(copy_claim),
            .c2h_lease_slot(copy_slot),.c2h_lease_length(copy_length),.c2h_marker_lines(copy_marker_lines),
            .c2h_done_valid(copy_done && private_bank_admit),.c2h_status(copy_status),.c2h_done_ready(copy_done_ready),
            .c2h_retire_valid(copy_drained && private_bank_admit),.c2h_drained(copy_drained),.c2h_retire_owner(copy_notice),
            .c2h_retire_accepted(copy_retire_accepted),.marker_valid(private_marker_valid),
            .marker_owner(private_marker_owner),.marker_accepted(private_marker_accepted),
            .release_valid(private_release_valid),.release_owner(private_release_owner),.release_accepted(private_release_accepted),
            .cancel_valid(1'b0),.cancel_owner('0),.cancel_accepted(),.discard_valid(1'b0),.backend_quiesced(1'b0),
            .discard_owner('0),.discard_accepted(),.occupied(private_occupied),.canceled(private_canceled),
            .h2c_debt(private_upload_debt),.c2h_debt(private_copy_debt),.h2c_owner(),.c2h_owner()
        );
        logic core_bank_admit,memory_bank_admit;
        assign private_bank_core_admit=core_bank_admit;
        p4_bank_a_interlock bank_interlock (
            .core_clk,.control_clk,.memory_clk(memory_clk[0]),
            .core_reset_n(reset_n),.control_reset_n(acquire_enable),
            .memory_reset_n(memory_reset_n[0]),.memory_ready(private_memory_ready),.memory_fault(bank_fault),
            .core_admit(core_bank_admit),.control_admit(private_bank_admit),.memory_admit(memory_bank_admit),
            .control_quarantined(private_bank_quarantined)
        );
        bank_a_upload_port upload_port (
            .core_clk,.control_clk,.memory_clk(memory_clk[0]),.reset_n,.link_ready,.bus_master,.config_valid,
            .bank_admit(core_bank_admit),.requester_id,.requester_id_next,.cmd_valid(upload_cmd_valid),
            .cmd_ready(upload_cmd_ready),.cmd_owner(upload_cmd_owner),.cmd_base(upload_cmd_base),
            .cmd_span(upload_cmd_span),.cmd_length(upload_cmd_length),.read_valid(native_read_valid),
            .read_offer(native_read_offer),.read_issue(native_read_issue),.read_tlp(native_read_tlp),
            .rx_valid(rx_sample_valid && rx_sample_enabled),.rx_sop(rx_sample_sop),.rx_eop(rx_sample_eop),
            .rx_error(rx_sample_error),.rx_tlp(rx_sample_tlp),.memory_request(upload_mem_request),
            .memory_response(upload_mem_response),.core_quarantined(upload_quarantine),.ledger_done_valid(upload_done),
            .ledger_done_ready(upload_done_ready && private_bank_admit),.ledger_status(upload_status),.ledger_retire_valid(upload_drained),
            .ledger_retire_accepted(upload_retire_accepted),.ledger_owner(upload_notice)
        );
        bank_a_c2h copy_port (
            .core_clk,.control_clk,.memory_clk(memory_clk[0]),.reset_n,.link_ready,.bus_master,.config_valid,
            .bank_admit(core_bank_admit),.memory_bank_admit,.requester_id,.requester_id_next,.cmd_valid(copy_cmd_valid),
            .cmd_ready(copy_cmd_ready),.cmd_owner(copy_cmd_owner),.grant_valid(copy_cmd_valid),.grant_owner(copy_cmd_owner),
            .grant_length(copy_cmd_length),.grant_marker_lines(copy_cmd_marker_lines),.cmd_host_base(copy_cmd_base),
            .cmd_host_span(copy_cmd_span),.cmd_marker(copy_cmd_marker),.tx_valid(native_write_valid),
            .tx_sop(native_write_sop),.tx_eop(native_write_eop),.tx_offer(native_write_offer),.tx_issue(native_write_issue),
            .tx_empty(native_write_empty),.tx_tlp(native_write_tlp),.base_request(base_request[0]),.base_response(base_response[0]),
            .upload_request(upload_mem_request),.upload_response(upload_mem_response),.memory_request(bridge_request[0]),
            .memory_response(bridge_response[0]),.bank_idle,.bank_fault,.base_read_empty,
            .core_quarantined(copy_quarantine),.ledger_done_valid(copy_done),.ledger_done_ready(copy_done_ready && private_bank_admit),
            .ledger_status(copy_status),.ledger_retire_valid(copy_drained),.ledger_retire_accepted(copy_retire_accepted),
            .ledger_owner(copy_notice)
        );
        hawkeye_dma_native_tx native_tx (
            .clk(core_clk),.reset_n,.link_ready,.hip_tx_ready,.legacy_valid,.legacy_sop,.legacy_eop,
            .legacy_empty,.legacy_tlp,.legacy_issue,.h2c_valid(native_read_valid), .h2c_offer(native_read_offer && core_bank_admit),
            .h2c_tlp(native_read_tlp),.h2c_issue(native_read_issue),.c2h_valid(native_write_valid),.c2h_sop(native_write_sop),
            .c2h_eop(native_write_eop),.c2h_empty(native_write_empty),.c2h_tlp(native_write_tlp),
            .c2h_offer(native_write_offer && core_bank_admit),.c2h_issue(native_write_issue),.hip_tx_valid,.hip_tx_sop,
            .hip_tx_eop,.hip_tx_empty,.hip_tx_tlp
        );
    end
endmodule
