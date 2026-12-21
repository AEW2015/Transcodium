// Native H2C attachment for the existing Bank A payload arbiter upload port.
module bank_a_upload_port import p4_three_slot_lease_pkg::*; import hawkeye_mem_pkg::*; #(
    parameter int SLOT_COUNT=3,
    parameter int H2C_READ_TAGS=4
) (
    input logic core_clk, control_clk, memory_clk, reset_n,
    input logic link_ready, bus_master, config_valid, bank_admit,
    input logic [15:0] requester_id, requester_id_next,
    input logic cmd_valid,
    input owner_t cmd_owner,
    input logic [63:0] cmd_base,
    input logic [31:0] cmd_span, cmd_length,
    output logic cmd_ready,
    output logic read_valid, read_offer,
    input logic read_issue,
    output logic [255:0] read_tlp,
    input logic rx_valid, rx_sop, rx_eop, rx_error,
    input logic [255:0] rx_tlp,
    output mem_request_t memory_request,
    input mem_response_t memory_response,
    output logic core_quarantined,
    output logic ledger_done_valid,
    input logic ledger_done_ready,
    output logic [2:0] ledger_status,
    output logic ledger_retire_valid,
    input logic ledger_retire_accepted,
    output owner_t ledger_owner
);
    localparam int SLOT_BITS=SLOT_COUNT==3 ? 2 : 1;
    mem_request_t core_write_request;
    mem_response_t core_write_response;
    logic engine_done,engine_held,engine_quarantine,engine_done_ready,engine_ready;
    logic cmd_arm_ready,grant,write_fault;
    logic [2:0] engine_status;
    logic [3:0] pending_pairs;
    wire take_pair=core_write_request.awvalid && core_write_response.awready &&
                   core_write_request.wvalid && core_write_response.wready;
    wire take_b=core_write_response.bvalid && core_write_request.bready;

    assign grant=bank_admit && cmd_arm_ready && int'(cmd_owner.slot)<SLOT_COUNT && !write_fault;
    assign cmd_ready=grant && engine_ready;

    // The existing write CDC accepts paired AW/W. Its returned B is the proof
    // that the pair left the asynchronous path and the physical Bank A queue.
    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) begin
            pending_pairs<=0;
            write_fault<=0;
        end else begin
            case ({take_pair,take_b})
                2'b10: pending_pairs<=pending_pairs+1'b1;
                2'b01: if (pending_pairs!=0) pending_pairs<=pending_pairs-1'b1;
                default: ;
            endcase
            if ((take_pair && !take_b && pending_pairs==4'hf) ||
                (take_b && (pending_pairs==0 || core_write_response.bid!=7'h7e)))
                write_fault<=1;
        end
    end

    hawkeye_dma_h2c #(.DUAL_SLOT(1),.SLOT_COUNT(SLOT_COUNT),.READ_TAGS(H2C_READ_TAGS),.REGISTER_RID_MATCH(1),.RECEIVE_TIMEOUT(16384),.SPECULATE_HEADER_COUNT(1),.REGISTER_READ_LENGTHS(1)) engine (
        .clk(core_clk),.reset_n,.link_up(link_ready),.bus_master,.config_valid,.requester_id,.requester_id_next,
        .cmd_valid(cmd_valid && grant),.slot_granted(grant),.cmd_ready(engine_ready),.slot_held(engine_held),
        .cmd_bank(1'b0),.cmd_slot(SLOT_BITS'(cmd_owner.slot)),.cmd_host_base(cmd_base),
        .cmd_host_span(cmd_span),.cmd_length,.read_valid,.read_offer,.read_issue,.read_tlp,
        .rx_valid,.rx_sop,.rx_eop,.rx_error,.rx_tlp,.mem_bank(),
        .mem_request(core_write_request),.mem_response(core_write_response),
        .done_valid(engine_done),.quarantine(engine_quarantine),.done_ready(engine_done_ready),.status(engine_status)
    );
    hawkeye_dma_write_cdc write_cdc (
        .core_clk,.memory_clk,.reset_n,.core_request(core_write_request),.core_response(core_write_response),
        .memory_request,.memory_response
    );
    native_terminal_bridge terminal (
        .core_clk,.control_clk,.reset_n,.cmd_taken(cmd_valid && cmd_ready),.cmd_owner,.cmd_arm_ready,
        .engine_done,.engine_held,.engine_quarantine(engine_quarantine || write_fault),
        .core_memory_drained(pending_pairs==0 && !take_pair && !write_fault),.engine_status,
        .engine_done_ready,.core_quarantined,.ledger_done_valid,.ledger_done_ready,
        .ledger_status,.ledger_retire_valid,.ledger_retire_accepted,.ledger_owner
    );
endmodule
