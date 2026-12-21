// BAR0 C2H assembly. The static lease lookup must match the full three-word tag
// and retain the source ownership until release_valid/release_ready.
module hawkeye_dma_c2h_top #(
    parameter int MEMORY_BANKS = 2,
    parameter bit DUAL_SLOT = 0,
    parameter int RESERVE_TIMEOUT = 250000,
    parameter bit REGISTER_RID_MATCH = 1'b0,
    parameter bit RAW_MARKER_LENGTH = 1'b0
) (
    input logic core_clk, reset_n, link_up, bus_master, config_valid,
    input logic [1:0] memory_clk, memory_reset_n,
    input logic [15:0] requester_id, requester_id_next,
    input logic [11:0] bar_address,
    input logic bar_write,
    input logic [31:0] bar_writedata,
    output logic [31:0] bar_readdata,
    output logic bar_selected, dma_busy,
    output logic reserve_valid, reserve_bank,
    output hawkeye_frame_pkg::frame_tag_t reserve_tag,
    input logic reserve_ready, reserve_slot,
    input logic [31:0] reserve_length, reserve_marker_length,
    output logic release_valid, release_ok,
    input logic release_ready,
    output logic tx_valid, tx_sop, tx_eop, tx_offer,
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
    typedef enum logic [2:0] {IDLE, SUBMIT, ACTIVE, WAIT_ACK, RELEASE, NOT_ACQUIRED, LOCKED} state_t;
    state_t state;
    logic [CLOCK_BITS-1:0] reserve_ticks;
    (* preserve, dont_retime *) logic reserve_pending;
    logic [31:0] target, cmd_host_span, cmd_marker, length;
    logic length_valid;
    localparam logic [31:0] MAX_RESULT = 32'h004c0000;
    localparam int MARKER_LINE_BITS = $clog2(((MAX_RESULT + 31) / 32) + 1);
    wire [31:0] marker_length = RAW_MARKER_LENGTH ? reserve_marker_length : reserve_length;
    (* preserve, dont_retime *) logic [MARKER_LINE_BITS-1:0] marker_lines;
    // The grant arrives in IDLE while the raw response is already stable.
    // Hold the captured offset in SUBMIT even if the engine stalls. The
    // engine rejects out-of-range full lengths before issuing any DMA.
    always_ff @(posedge core_clk)
        if (state != SUBMIT)
            marker_lines <= MARKER_LINE_BITS'(marker_length[31:5]) +
                            MARKER_LINE_BITS'(|marker_length[4:0]);
    wire [31:0] visible_length = length_valid ? length : 32'd0;
    logic [63:0] cmd_host_base;
    // Capture a decoded command every cycle. The shared BAR read address
    // follows the same edge, so a read after a write sees its new state.
    (* preserve, dont_retime *) logic [7:0] write_word;
    (* preserve, dont_retime *) logic go_q, ack_q;
    logic [31:0] write_data_q;
    logic [11:0] read_address_q;
    always_ff @(posedge core_clk) begin
        write_data_q <= bar_writedata;
        read_address_q <= bar_address;
    end
    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) begin
            write_word <= '0;
            go_q <= 0;
            ack_q <= 0;
        end else begin
            write_word <= bar_write ?
                {bar_address == SEQUENCE, bar_address == EPOCH,
                 bar_address == GENERATION, bar_address == TARGET,
                 bar_address == MARKER, bar_address == SPAN,
                 bar_address == HOST_HI, bar_address == HOST_LO} : '0;
            go_q <= bar_write && bar_address == GO && bar_writedata == 1;
            ack_q <= bar_write && bar_address == ACK && bar_writedata == 1;
        end
    end

    wire accepts_bar = state == IDLE && !reserve_pending;
    wire starts_reservation = accepts_bar && go_q && target[31:1] == 0;
    wire reserve_expired = reserve_ticks == CLOCK_BITS'(RESERVE_TIMEOUT);

    // Keep reservation admission independent of the ACK and release phase decode.
    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) reserve_pending <= 0;
        else reserve_pending <= starts_reservation || (reserve_pending && !reserve_ready && !reserve_expired);
    end

    logic slot, cmd_ready, done_valid, done_ready, quarantine, memory_bank;
    logic [2:0] final_status, status;
    mem_request_t core_request;
    mem_response_t core_response [2];

    assign bar_selected = bar_address >= ID && bar_address < 12'h500;
    assign dma_busy = reserve_pending || (state != IDLE && state != NOT_ACQUIRED);
    assign reserve_valid = reserve_pending;
    assign reserve_bank = target[0];
    assign release_valid = state == RELEASE;
    assign release_ok = final_status == 0;
    (* preserve, dont_retime *) logic clear_descriptor;
    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) clear_descriptor <= 0;
        else clear_descriptor <= (state == NOT_ACQUIRED && ack_q) || (state == RELEASE && release_ready);
    end
    // The registered release state confirms the host has acknowledged the marker.
    // The child can retire here while the outer FSM returns the held lease.
    assign done_ready = release_valid;

    always_comb begin
        bar_readdata = 0;
        case (read_address_q)
            ID: bar_readdata = 32'h48444332;
            CAPS: bar_readdata = 32'd2;
            STATUS: bar_readdata = {21'd0, final_status, 4'd0, state == LOCKED,
                                    (state == WAIT_ACK || state == NOT_ACQUIRED || state == LOCKED) && final_status != 0,
                                    state == WAIT_ACK || state == NOT_ACQUIRED || state == LOCKED, dma_busy};
            LENGTH: bar_readdata = visible_length;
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
            length_valid <= 0;
            slot <= 0;
            reserve_tag <= '0;
        end else begin
            // Retiring a descriptor enters IDLE immediately. Its private
            // address/span clear finishes before any new lease can submit.
            if (clear_descriptor) begin
                cmd_host_base <= 0;
                cmd_host_span <= 0;
            end
            case (state)
                IDLE: if (accepts_bar) begin
                    if (write_word[0]) cmd_host_base[31:0] <= write_data_q;
                    if (write_word[1]) cmd_host_base[63:32] <= write_data_q;
                    if (write_word[2]) cmd_host_span <= write_data_q;
                    if (write_word[3]) cmd_marker <= write_data_q;
                    if (write_word[4]) target <= write_data_q;
                    if (write_word[5]) reserve_tag.persona_epoch <= write_data_q;
                    if (write_word[6]) reserve_tag.stream_epoch <= write_data_q;
                    if (write_word[7]) reserve_tag.sequence_id <= write_data_q;
                    if (go_q) begin
                        final_status <= target[31:1] == 0 ? 3'd0 : 3'd6;
                        length_valid <= 0;
                        reserve_ticks <= 0;
                        if (target[31:1] != 0) state <= NOT_ACQUIRED;
                    end
                end
                SUBMIT: if (cmd_ready) state <= ACTIVE;
                ACTIVE: if (done_valid) begin
                    final_status <= status;
                    state <= quarantine ? LOCKED : WAIT_ACK;
                end
                WAIT_ACK: if (ack_q) state <= RELEASE;
                RELEASE: if (release_ready) begin
                    state <= IDLE;
                    final_status <= 0;
                end
                NOT_ACQUIRED: if (ack_q) begin
                    state <= IDLE;
                    final_status <= 0;
                end
                LOCKED: begin end
                default: state <= LOCKED;
            endcase
            if (reserve_pending) begin
                if (reserve_ready) begin
                    length <= reserve_length;
                    length_valid <= 1;
                    slot <= reserve_slot;
                    state <= SUBMIT;
                end else if (reserve_expired) begin
                    final_status <= 7;
                    state <= NOT_ACQUIRED;
                end else reserve_ticks <= reserve_ticks + 1'b1;
            end
        end
    end

    hawkeye_dma_c2h #(.REGISTER_RID_MATCH(REGISTER_RID_MATCH), .DUAL_SLOT(DUAL_SLOT),
                      .CAPTURED_MARKER_LINES(1'b1), .MAX_RESULT(MAX_RESULT)) download (
        .clk(core_clk), .reset_n, .link_up, .bus_master, .config_valid, .requester_id, .requester_id_next,
        .cmd_valid(state == SUBMIT), .lease_granted(state == SUBMIT),
        .lease_bank(reserve_bank), .lease_slot(slot), .lease_length(visible_length),
        .lease_marker_lines(28'(marker_lines)), .cmd_ready, .lease_held(),
        .cmd_host_base, .cmd_host_span, .cmd_marker, .mem_bank(memory_bank),
        .mem_request(core_request), .mem_response(core_response[memory_bank]),
        .tx_valid, .tx_sop, .tx_eop, .tx_offer, .tx_issue, .tx_empty, .tx_tlp, .done_valid, .quarantine, .done_ready, .status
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
