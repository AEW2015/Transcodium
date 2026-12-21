// Private replacement for the C2H portion of the Bank A payload path.
module bank_a_c2h import p4_three_slot_lease_pkg::*; import hawkeye_mem_pkg::*; #(
    parameter bit THIRD_SLOT=1
) (
    input logic core_clk, control_clk, memory_clk, reset_n,
    input logic link_ready, bus_master, config_valid, bank_admit, memory_bank_admit,
    input logic [15:0] requester_id, requester_id_next,
    input logic cmd_valid, grant_valid,
    input owner_t cmd_owner, grant_owner,
    input logic [31:0] grant_length,
    input logic [27:0] grant_marker_lines,
    input logic [63:0] cmd_host_base,
    input logic [31:0] cmd_host_span, cmd_marker,
    output logic cmd_ready,
    output logic tx_valid, tx_sop, tx_eop, tx_offer,
    input logic tx_issue,
    output logic [1:0] tx_empty,
    output logic [255:0] tx_tlp,
    input mem_request_t base_request, upload_request,
    output mem_response_t base_response, upload_response,
    output mem_request_t memory_request,
    input mem_response_t memory_response,
    output logic bank_idle, bank_fault, base_read_empty, core_quarantined,
    output logic ledger_done_valid,
    input logic ledger_done_ready,
    output logic [2:0] ledger_status,
    output logic ledger_retire_valid,
    input logic ledger_retire_accepted,
    output owner_t ledger_owner
);
    localparam int SLOT_BITS=THIRD_SLOT ? 2 : 1;
    mem_request_t core_read_request, bank_read_request;
    mem_response_t core_read_response, bank_read_response;
    logic engine_done, engine_held, engine_quarantine, engine_done_ready, engine_ready;
    logic cmd_arm_ready, admitted_grant, read_fault, core_memory_drained;
    logic [2:0] engine_status;
    logic [4:0] remaining;
    logic [6:0] outstanding_id;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] bank_fault_sync;
    wire take_ar=core_read_request.arvalid && core_read_response.arready;
    wire take_r=core_read_response.rvalid && core_read_request.rready;

    assign admitted_grant=grant_valid && cmd_owner==grant_owner &&
                          cmd_owner.slot<(THIRD_SLOT ? 2'd3 : 2'd2) &&
                          cmd_arm_ready && bank_admit && !bank_fault_sync[1] && !read_fault;
    assign cmd_ready=admitted_grant && engine_ready;

    // Count from public handshakes after the real read CDC. The final exact R
    // beat proves the corresponding address has left the CDC and shared bank.
    assign core_memory_drained=remaining==0 && !take_ar && !read_fault;
    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) begin
            remaining<=0;
            outstanding_id<=0;
            read_fault<=0;
            bank_fault_sync<=0;
        end else begin
            bank_fault_sync<={bank_fault_sync[0], bank_fault};
            if (take_ar) begin
                remaining<={1'b0,core_read_request.arlen[3:0]}+5'd1;
                outstanding_id<=core_read_request.arid;
                if (remaining!=0 || core_read_request.arlen[7:4]!=0)
                    read_fault<=1;
            end else if (take_r) begin
                if (remaining!=0) remaining<=remaining-5'd1;
                if (remaining==0 || core_read_response.rid!=outstanding_id ||
                    core_read_response.rresp!=0 || core_read_response.rlast!=(remaining==1))
                    read_fault<=1;
            end
        end
    end

    hawkeye_dma_c2h #(.DUAL_SLOT(1),.THIRD_SLOT(THIRD_SLOT),
                      .REGISTER_RID_MATCH(1),.CAPTURED_MARKER_LINES(1)) read_engine (
        .clk(core_clk),.reset_n,.link_up(link_ready),.bus_master,.config_valid,
        .requester_id,.requester_id_next,.cmd_valid(cmd_valid && admitted_grant),
        .lease_granted(admitted_grant),.lease_bank(1'b0),.lease_slot(SLOT_BITS'(grant_owner.slot)),
        .lease_length(grant_length),.lease_marker_lines(grant_marker_lines),.cmd_ready(engine_ready),
        .lease_held(engine_held),.cmd_host_base,.cmd_host_span,.cmd_marker,.mem_bank(),
        .mem_request(core_read_request),.mem_response(core_read_response),
        .tx_valid,.tx_sop,.tx_eop,.tx_offer,.tx_issue,.tx_empty,.tx_tlp,
        .done_valid(engine_done),.quarantine(engine_quarantine),.done_ready(engine_done_ready),.status(engine_status)
    );

    native_terminal_bridge terminal (
        .core_clk,.control_clk,.reset_n,.cmd_taken(cmd_valid && cmd_ready),.cmd_owner,.cmd_arm_ready,
        .engine_done,.engine_held,.engine_quarantine(engine_quarantine || read_fault),
        .core_memory_drained,.engine_status,.engine_done_ready,.core_quarantined,
        .ledger_done_valid,.ledger_done_ready,.ledger_status,.ledger_retire_valid,.ledger_retire_accepted,.ledger_owner
    );

    hawkeye_c2h_burst_read_cdc read_cdc (
        .core_clk,.mem_clk(memory_clk),.reset_n,
        .core_request(core_read_request),.core_response(core_read_response),
        .mem_request(bank_read_request),.mem_response(bank_read_response)
    );
    hawkeye_dma_bank_arbiter #(.WRITE_DEPTH(16)) bank (
        .clk(memory_clk),.reset_n,.admit(memory_bank_admit),.base_request,.upload_request,.download_request(bank_read_request),
        .base_response,.upload_response,.download_response(bank_read_response),
        .memory_request,.memory_response,.idle(bank_idle),.protocol_fault(bank_fault),.base_read_empty
    );
endmodule
