// BAR0 C2H assembly. The static lease lookup must match the full three-word tag
// and retain the source ownership until release_valid/release_ready.
module hawkeye_dma_c2h_top #(
    parameter int MEMORY_BANKS = 2,
    parameter bit DUAL_SLOT = 0,
    parameter int RESERVE_TIMEOUT = 250000
) (
    input logic core_clk, reset_n, link_up, bus_master, config_valid,
    input logic [1:0] memory_clk, memory_reset_n,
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
    output logic tx_valid, tx_sop, tx_eop,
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
    assign done_ready = state == WAIT_ACK && bar_write && bar_address == ACK && bar_writedata == 1;

    always_comb begin
        bar_readdata = 0;
        case (bar_address)
            ID: bar_readdata = 32'h48444332;
            CAPS: bar_readdata = 32'd2;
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
            cmd_host_base <= 0;
            cmd_host_span <= 0;
            cmd_marker <= 0;
            target <= 0;
            length <= 0;
            slot <= 0;
            reserve_tag <= '0;
        end else begin
            case (state)
                IDLE: if (bar_write) begin
                    case (bar_address)
                        HOST_LO: cmd_host_base[31:0] <= bar_writedata;
                        HOST_HI: cmd_host_base[63:32] <= bar_writedata;
                        SPAN: cmd_host_span <= bar_writedata;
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
                    cmd_host_base <= 0;
                    cmd_host_span <= 0;
                end
                NOT_ACQUIRED: if (bar_write && bar_address == ACK && bar_writedata == 1) begin
                    state <= IDLE;
                    final_status <= 0;
                    cmd_host_base <= 0;
                    cmd_host_span <= 0;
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
        .tx_valid, .tx_sop, .tx_eop, .tx_issue, .tx_empty, .tx_tlp, .done_valid, .quarantine, .done_ready, .status
    );

    for (genvar bank = 0; bank < MEMORY_BANKS; bank++) begin : crossing
        wire selected = memory_bank == 1'(bank);
        mem_request_t request;
        always_comb begin
            request = core_request;
            request.arvalid = selected && core_request.arvalid;
            request.rready = selected && core_request.rready;
        end
        hawkeye_c2h_burst_read_cdc read_cdc (
            .core_clk, .mem_clk(memory_clk[bank]), .reset_n(reset_n && memory_reset_n[bank]),
            .core_request(request), .core_response(core_response[bank]),
            .mem_request(bank_request[bank]), .mem_response(bank_response[bank])
        );
    end
    for (genvar bank = MEMORY_BANKS; bank < 2; bank++) begin : inactive_banks
        assign core_response[bank] = '0;
        assign bank_request[bank] = '0;
    end
endmodule
