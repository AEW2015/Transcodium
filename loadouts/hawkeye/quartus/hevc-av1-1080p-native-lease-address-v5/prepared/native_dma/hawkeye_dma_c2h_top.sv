// BAR0 C2H assembly. The static lease lookup must match the full three-word tag
// and retain the source ownership until release_valid/release_ready.
module hawkeye_dma_c2h_top #(
    parameter int MEMORY_BANKS = 2,
    parameter bit DUAL_SLOT = 0,
    parameter int RESERVE_TIMEOUT = 250000
) (
    input logic core_clk, reset_n, link_up, bus_master, config_valid,
    input logic [1:0] memory_clk,
    input logic [15:0] requester_id,
    input logic [11:0] bar_address,
    input logic bar_write,
    input logic [31:0] bar_writedata,
    output logic [31:0] bar_readdata,
    output logic bar_selected, dma_busy,
    output logic reserve_valid, reserve_bank,
    output hawkeye_frame_pkg::frame_tag_t reserve_tag,
    input logic reserve_ready, reserve_slot,
    input logic [31:0] reserve_length,
    output logic release_valid, release_ok,
    input logic release_ready,
    output logic tx_valid, tx_sop, tx_eop, tx_data_offer,
    input logic tx_issue,
    output logic [1:0] tx_empty,
    output logic [255:0] tx_tlp,
    output hawkeye_mem_pkg::mem_request_t bank_request [2],
    input hawkeye_mem_pkg::mem_response_t bank_response [2]
);
    import hawkeye_mem_pkg::*;
    localparam logic [11:0] ID = 12'h480, CAPS = 12'h488, HOST_LO = 12'h490,
        HOST_HI = 12'h498, SPAN = 12'h4a0, MARKER = 12'h4a8, TARGET = 12'h4b0,
        GENERATION = 12'h4b8, EPOCH = 12'h4c0, SEQUENCE = 12'h4c8, GO = 12'h4d0,
        STATUS = 12'h4d8, LENGTH = 12'h4e0, ACK = 12'h4e8;
    localparam int CLOCK_BITS = $clog2(RESERVE_TIMEOUT + 1);
    typedef enum logic [2:0] {IDLE, RESERVE, SUBMIT, ACTIVE, WAIT_ACK, RELEASE, NOT_ACQUIRED, LOCKED} state_t;
    state_t state;
    logic [CLOCK_BITS-1:0] reserve_ticks;
    logic [31:0] target, cmd_host_span, cmd_marker, length;
    logic [63:0] cmd_host_base;
    logic clear_host_descriptor;
    logic slot, cmd_ready, done_valid, done_ready, quarantine, memory_bank;
    logic [2:0] final_status, status;
    mem_request_t core_request;
    mem_response_t core_response [2];

    assign bar_selected = bar_address >= ID && bar_address < 12'h500;
    assign dma_busy = state != IDLE && state != NOT_ACQUIRED;
    assign reserve_valid = state == RESERVE;
    assign reserve_bank = target[0];
    assign release_valid = state == RELEASE;
    assign release_ok = final_status == 0;
    wire ack_requested = bar_write && bar_address == ACK && bar_writedata == 1;
    assign done_ready = state == WAIT_ACK && ack_requested;

    wire descriptor_write = state == IDLE && bar_write;
    wire write_host_low = descriptor_write && bar_address == HOST_LO;
    wire write_host_high = descriptor_write && bar_address == HOST_HI;
    wire write_host_span = descriptor_write && bar_address == SPAN;

    // A retired lease must stop contributing to later commands. Clear its
    // descriptor after the release edge, away from the full tag comparison.
    // A new BAR write in that cycle takes precedence for its addressed field.
    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) begin
            clear_host_descriptor <= 0;
            cmd_host_base <= 0;
            cmd_host_span <= 0;
        end else begin
            clear_host_descriptor <= (state == RELEASE && release_ready) || (state == NOT_ACQUIRED && ack_requested);
            if (clear_host_descriptor || write_host_low)
                cmd_host_base[31:0] <= write_host_low ? bar_writedata : 32'd0;
            if (clear_host_descriptor || write_host_high)
                cmd_host_base[63:32] <= write_host_high ? bar_writedata : 32'd0;
            if (clear_host_descriptor || write_host_span)
                cmd_host_span <= write_host_span ? bar_writedata : 32'd0;
        end
    end

    always_comb begin
        bar_readdata = 0;
        case (bar_address)
            ID: bar_readdata = 32'h48444332;
            CAPS: bar_readdata = 32'd1;
            STATUS: bar_readdata = {21'd0, final_status, 4'd0, state == LOCKED,
                                    (state == WAIT_ACK || state == NOT_ACQUIRED || state == LOCKED) && final_status != 0,
                                    state == WAIT_ACK || state == NOT_ACQUIRED || state == LOCKED, dma_busy};
            LENGTH: bar_readdata = length;
            default: begin end
        endcase
    end

    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= IDLE;
            reserve_ticks <= 0;
            final_status <= 0;
            cmd_marker <= 0;
            target <= 0;
            length <= 0;
            slot <= 0;
            reserve_tag <= '0;
        end else begin
            case (state)
                IDLE: if (bar_write) begin
                    case (bar_address)
                        MARKER: cmd_marker <= bar_writedata;
                        TARGET: target <= bar_writedata;
                        GENERATION: reserve_tag.persona_epoch <= bar_writedata;
                        EPOCH: reserve_tag.stream_epoch <= bar_writedata;
                        SEQUENCE: reserve_tag.sequence_id <= bar_writedata;
                        GO: if (bar_writedata == 1) begin
                            final_status <= target[31:1] == 0 ? 3'd0 : 3'd6;
                            length <= 0;
                            reserve_ticks <= 0;
                            state <= target[31:1] == 0 ? RESERVE : NOT_ACQUIRED;
                        end
                        default: begin end
                    endcase
                end
                RESERVE: if (reserve_ready) begin
                    length <= reserve_length;
                    slot <= reserve_slot;
                    state <= SUBMIT;
                end else if (reserve_ticks == CLOCK_BITS'(RESERVE_TIMEOUT)) begin
                    final_status <= 7;
                    state <= NOT_ACQUIRED;
                end else reserve_ticks <= reserve_ticks + 1'b1;
                SUBMIT: if (cmd_ready) state <= ACTIVE;
                ACTIVE: if (done_valid) begin
                    final_status <= status;
                    state <= quarantine ? LOCKED : WAIT_ACK;
                end
                WAIT_ACK: if (done_ready) state <= RELEASE;
                RELEASE: if (release_ready) begin
                    state <= IDLE;
                    final_status <= 0;
                end
                NOT_ACQUIRED: if (ack_requested) begin
                    state <= IDLE;
                    final_status <= 0;
                end
                LOCKED: begin end
                default: state <= LOCKED;
            endcase
        end
    end

    hawkeye_dma_c2h #(.DUAL_SLOT(DUAL_SLOT)) download (
        .clk(core_clk), .reset_n, .link_up, .bus_master, .config_valid, .requester_id,
        .cmd_valid(state == SUBMIT), .lease_granted(state == SUBMIT),
        .lease_bank(reserve_bank), .lease_slot(slot), .lease_length(length), .cmd_ready, .lease_held(),
        .cmd_host_base, .cmd_host_span, .cmd_marker, .mem_bank(memory_bank),
        .mem_request(core_request), .mem_response(core_response[memory_bank]),
        .tx_valid, .tx_sop, .tx_eop, .tx_data_offer, .tx_issue, .tx_empty, .tx_tlp, .done_valid, .quarantine, .done_ready, .status
    );

    for (genvar bank = 0; bank < MEMORY_BANKS; bank++) begin : crossing
        wire selected = memory_bank == 1'(bank);
        logic core_read_ready, core_read_valid, bank_read_valid, bank_reply_ready;
        logic [265:0] core_reply;
        logic [70:0] bank_read;
        mem_request_t request;
        mem_response_t response;
        mem_response_t memory_response;
        assign memory_response = bank_response[bank];
        hawkeye_transaction_cdc #(.REQUEST_WIDTH(71), .RESPONSE_WIDTH(266)) read_cdc (
            .source_clk(core_clk), .target_clk(memory_clk[bank]), .reset_n,
            .source_request_valid(selected && core_request.arvalid),
            .source_request_ready(core_read_ready), .source_request({core_request.araddr, core_request.arid}),
            .source_response_valid(core_read_valid), .source_response_ready(selected && core_request.rready),
            .source_response(core_reply), .target_request_valid(bank_read_valid),
            .target_request_ready(memory_response.arready), .target_request(bank_read),
            .target_response_valid(memory_response.rvalid), .target_response_ready(bank_reply_ready),
            .target_response({memory_response.rdata, memory_response.rid, memory_response.rresp, memory_response.rlast})
        );
        always_comb begin
            request = '0;
            request.arvalid = bank_read_valid;
            {request.araddr, request.arid} = bank_read;
            request.rready = bank_reply_ready;
            response = '0;
            response.arready = core_read_ready;
            response.rvalid = core_read_valid;
            {response.rdata, response.rid, response.rresp, response.rlast} = core_reply;
        end
        assign bank_request[bank] = request;
        assign core_response[bank] = response;
    end
    for (genvar bank = MEMORY_BANKS; bank < 2; bank++) begin : inactive_banks
        assign core_response[bank] = '0;
        assign bank_request[bank] = '0;
    end
endmodule
