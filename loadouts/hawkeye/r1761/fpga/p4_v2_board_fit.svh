// Fixed M6 cold boot persona. Both codec contexts process the same sequence.
if (P4_V2) begin : p4_v2
    import hawkeye_frame_pkg::*;
    import hawkeye_mem_pkg::*;
    wire pcie_clk=pcie_mailbox_clk, control_clk=clk_125m;
    wire reset_n=pcie_mailbox_reset_n;
    wire [31:0] persona_epoch=32'd1, stream_epoch=32'd101;
    wire control_admit, core_admit, memory_admit, quarantined;
    wire codec_fault, mem_fault, arb_fault, codec_empty, bank_empty, base_empty;
    wire upload_control_stop, copy_control_stop, upload_stop, copy_stop;
    wire native_fault, bar_fault, h2c_quarantined, copy_quarantined;
    wire reserve, uploaded, ack, can_reserve, commit_ok, out_valid, ack_ok;
    wire [31:0] in_bytes, out_bytes;
    wire [2:0] in_slot, uploaded_slot, out_slot, ack_slot;
    wire [63:0] in_addr, out_addr;
    wire [5:0] codec_occupied;
    wire frame_tag_t in_tag, uploaded_tag, out_tag, ack_tag;
    wire mem_request_t upload_request,download_request;
    wire mem_response_t upload_response,download_response;
    wire upload_valid, upload_ready, upload_accepted, upload_idle;
    wire [2:0] upload_slot, fence_slot, copy_slot, release_slot;
    wire frame_tag_t upload_tag, fence_tag, copy_tag, release_tag;
    wire [31:0] upload_length, upload_span, fence_length, copy_length, copy_host_span, copy_cookie;
    wire [63:0] upload_base, fence_address, copy_source, copy_host_base;
    wire [27:0] copy_marker_lines;
    wire fence_valid, fence_ready, copy_valid, release_valid, release_ready, terminal_ready;
    wire copy_ready, terminal_valid, copy_drained;
    wire [2:0] terminal_slot, terminal_status;
    wire frame_tag_t terminal_tag;
    wire [31:0] terminal_cookie;
    wire h2c_valid, h2c_terminal_ready, h2c_ready, h2c_terminal_valid, h2c_drained;
    wire [2:0] h2c_slot, h2c_terminal_slot, h2c_terminal_status;
    wire [31:0] h2c_length,h2c_span;
    wire [63:0] h2c_base,h2c_address;
    wire frame_tag_t h2c_tag, h2c_terminal_tag;
    wire admission_closed, close_complete;
    logic failed;
    wire core_quarantined;
    wire control_cancel=codec_fault || quarantined;
    wire pcie_cancel=failed || core_quarantined;
    // Never clear a stopped owner by software. Record all component failures,
    // with a registered return path so the individual stops cannot feed back.
    always_ff @(posedge pcie_clk or negedge reset_n) begin
        if (!reset_n) failed<=0;
        else if (bar_fault || native_fault || h2c_quarantined || copy_quarantined ||
                 upload_stop || copy_stop || core_quarantined) failed<=1;
    end
    // Allow the local admission sampler to observe a physical Bank A reset
    // before any DDR arbiter or command stage can leave that same reset.
    (* preserve, dont_retime, altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] bank_reset_release = 0;
    always_ff @(posedge a_memory_clk or negedge a_memory_reset_n) begin
        if (!a_memory_reset_n) bank_reset_release <= 0;
        else bank_reset_release <= {bank_reset_release[0], 1'b1};
    end

    mem_request_t codec_bank_request;
    mem_response_t codec_bank_response;
    wire codec_mux_empty, codec_command_empty;

    // Break the ready path between the lane join and the host arbiter.
    // Each command queue owns its fields while the downstream port stalls.
    p4_v2_write_command_pipeline #(.PIPE_READ_ADDRESS(1'b1)) codec_bank_commands (
        .clk(a_memory_clk), .reset_n(bank_reset_release[1]),
        .input_request(codec_bank_request), .input_response(codec_bank_response),
        .output_request(v2_codec_request), .output_response(persona_response_a),
        .empty(codec_command_empty)
    );
    assign codec_empty = codec_mux_empty && codec_command_empty;

    m6_dual_codec dut (
        .clk(control_clk), .memory_clk(a_memory_clk),.memory_reset_n(bank_reset_release[1]),
        .rst(persona_reset),
        .fault(codec_fault),.occupied(codec_occupied),.bank_idle(codec_mux_empty),
        .scratch_req,.scratch_rsp,.bank_req(codec_bank_request),.bank_rsp(codec_bank_response),.*);
    m6_upload_bridge #(.BAR_FIELDS_LOCKED_WHILE_VALID(1'b1),
                       .NATIVE_TERMINAL_OWNER_STABLE(1'b1)) uploader (
        .control_quarantined(upload_control_stop),
        .pcie_quarantined(upload_stop),.*);
    m6_copy_mailbox #(.STABLE_CREDIT_RELEASE(1'b1)) mailbox_copy (
        .credits_quarantined(bar_fault),
        .control_quarantined(copy_control_stop),.pcie_quarantined(copy_stop),.*);

    // Update the PCIe ledger only from round trips completed by the codec.
    // A pending transaction holds its own busy indication until that point.
    logic [5:0] owned;
    wire acquired=upload_valid && upload_ready && upload_accepted;
    wire retired=release_valid && release_ready;
    always_ff @(posedge pcie_clk or negedge reset_n) begin
        if (!reset_n) owned<=0;
        else begin
            if (acquired) owned[upload_slot]<=1;
            if (retired) owned[release_slot]<=0;
        end
    end
    logic ctrl_empty_q, mem_empty_q;
    always_ff @(posedge control_clk or negedge fit_reset_n)
        if (!fit_reset_n) ctrl_empty_q<=0;
        else ctrl_empty_q<=control_admit && !(|codec_occupied) && !codec_fault &&
                            !upload_control_stop && !copy_control_stop;
    always_ff @(posedge a_memory_clk or negedge a_memory_reset_n)
        if (!a_memory_reset_n) mem_empty_q<=0;
        else mem_empty_q<=memory_admit && scratch_idle && codec_empty && bank_empty && a_ddr_idle &&
                          base_empty && !mem_fault && !arb_fault;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] ctrl_clear, mem_clear;
    logic [3:0] idle_history;
    always_ff @(posedge pcie_clk or negedge reset_n) begin
        if (!reset_n) begin ctrl_clear<=0; mem_clear<=0; idle_history<=0; end
        else begin
            ctrl_clear<={ctrl_clear[0],ctrl_empty_q};
            mem_clear<={mem_clear[0],mem_empty_q};
            if ((|owned) || !upload_idle || !h2c_drained || !copy_drained ||
                !core_admit || failed || !ctrl_clear[1] || !mem_clear[1]) idle_history<=0;
            else idle_history<={idle_history[2:0],1'b1};
        end
    end
    assign v2_control_idle=control_admit && ctrl_empty_q;
    assign v2_core_idle=core_admit && idle_history[3] && !(|owned) && !failed;
    assign v2_bulk_busy=!v2_core_idle;
    // 0x800..0x828 is already HCM1. The private window is at 0x900.
    // Use the one-clock staged return bank of the split HIP completion mux.
    wire select_now = bar_address[11:8]==4'h9;
    wire [11:0] early_offset = {select_now ? 4'h8 : 4'h0,bar_address[7:0]};
    logic [11:0] offset;
    logic write_valid, build_id_lo, build_id_hi;
    logic [31:0] write_data;
    wire [31:0] window_data;
    always_ff @(posedge pcie_clk) begin
        offset<=early_offset;
        write_data<=bar_writedata;
        build_id_lo<=early_offset==12'h8e8;
        build_id_hi<=early_offset==12'h8f0;
    end
    always_ff @(posedge pcie_clk or negedge reset_n)
        if (!reset_n) write_valid<=0;
        else write_valid<=select_now && bar_write && bar_address[2:0]==0;
    assign v2_payload_select=select_now;
    assign v2_payload_selects={select_now,1'b0};
    wire [31:0] arm_read;
    wire parked, saw_master_off, park_ready;
    wire state_csr = offset==12'h8f8;
    wire park_request = state_csr && write_valid && write_data==32'h5041524b;
    wire resume_request = state_csr && write_valid && write_data==32'h57414b45;
    wire [31:0] owner_state = state_csr ?
        {25'd0,saw_master_off,core_bus_master,parked,4'd0} : 0;
    hawkeye_boot_admission admission (
        .link_up(core_link), .config_valid(core_config_valid), .bus_master(core_bus_master),
        .bar_up(core_m6_bar_up), .failed(pcie_cancel), .owned,
        .offset, .write_valid, .write_data, .arm_read,
        .core_clk(pcie_clk),.control_clk,.memory_clk(a_memory_clk),
        .core_reset_n(reset_n),.control_reset_n(fit_reset_n && boot_ready),.memory_reset_n(a_memory_reset_n),
        .memory_ready(a_memory_ready && scratch_ready),.memory_fault(mem_fault || arb_fault || scratch_fault),
        .core_admit,.control_admit,.memory_admit,.control_quarantined(quarantined),.core_quarantined);
    assign v2_payload_read=owner_state | arm_read | window_data | ({32{build_id_lo}} & BASE_ID[223:192]) |
                                         ({32{build_id_hi}} & BASE_ID[255:224]);
    assign v2_payload_sources={v2_payload_read,32'd0};
    m6_bar_window #(.STAGED_BAR_DECODE(1'b1), .STAGED_TERMINAL_OWNER(1'b1)) bar (
        .clk(pcie_clk),.reset_n(core_m6_bar_up),.enable(1'b1),.write_full(1'b1),.early_offset,
        .write_valid(write_valid && core_admit && core_bus_master && !state_csr && !parked),
        .interlock_ok(core_admit),.abort(pcie_cancel),.fault(bar_fault),.selected(),
        .occupied(owned),.codec_idle(v2_core_idle),.memory_idle(v2_core_idle),
        .copy_idle(copy_drained),.read_data(window_data),.*);

    m6_native #(.USE_REQUESTER_CHANGE(1'b1), .M6_MAILBOX_SAMPLERS(1'b1)) payload_dma (
        .core_clk(pcie_clk),.memory_clk(a_memory_clk),.bank_admit(core_admit),
        .reset_n(core_m6_native_up),.h2c_mailbox_up(core_m6_h2c_up),
        .abort(pcie_cancel),.link_ready(core_link),.bus_master(core_bus_master),
        .config_valid(core_config_valid),.requester_id(core_requester),.requester_id_next(core_requester_next),
        .requester_id_changing(core_requester_changes), .requester_id_pending(core_requester_pending),
        .legacy_issue(legacy_issue_v2),.rx_valid(core_rx_valid),.rx_sop(core_rx_sop),.rx_eop(core_rx_eop),
        .rx_error(core_rx_error),.rx_tlp(core_rx_tlp),.hip_tx_valid(v2_hip_valid),.hip_tx_sop(v2_hip_sop),
        .hip_tx_eop(v2_hip_eop),.hip_tx_empty(v2_hip_empty),.hip_tx_tlp(v2_hip_tlp),.*);
    hawkeye_dma_bank_arbiter #(.WRITE_DEPTH(16), .REGISTER_BASE_READ_OUTPUT(1'b1), .REGISTERED_WRITE_ROOM(1'b1)) host_mux (
        .clk(a_memory_clk),.reset_n(bank_reset_release[1]),.admit(memory_admit),
        .base_request(base_request[0]),.base_response(v2_base_response[0]),
        .upload_request,.upload_response,.download_request,.download_response,
        .memory_request(v2_bridge_request[0]),.memory_response(payload_bridge_response[0]),
        .idle(bank_empty),.protocol_fault(arb_fault),.base_read_empty(base_empty));
    assign v2_bridge_request[1]='0;
    assign v2_base_response[1]='0;
    assign v2_bridge_idle={b_idle,bank_empty && a_ddr_idle};
    assign v2_base_read_empty={1'b1,base_empty};
end
