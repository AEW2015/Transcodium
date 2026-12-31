// PCIe BAR upload attempts and fenced H2C terminal retirement for one stream.
module m6_upload_bridge import hawkeye_frame_pkg::*; #(
    parameter bit BAR_FIELDS_LOCKED_WHILE_VALID = 0,
    parameter bit NATIVE_TERMINAL_OWNER_STABLE = 0
) (
    input logic control_clk, pcie_clk, reset_n,
    input logic control_cancel, pcie_cancel, h2c_quarantined,
    output logic control_quarantined, pcie_quarantined, upload_idle,

    input logic upload_valid,
    output logic upload_ready, upload_accepted,
    input logic [2:0] upload_slot,
    input frame_tag_t upload_tag,
    input logic [31:0] upload_length, upload_span,
    input logic [63:0] upload_base,

    output logic reserve,
    input logic can_reserve,
    input logic [2:0] in_slot,
    output frame_tag_t in_tag,
    output logic [31:0] in_bytes,
    input logic [63:0] in_addr,
    output logic uploaded,
    output logic [2:0] uploaded_slot,
    output frame_tag_t uploaded_tag,
    input logic commit_ok,

    output logic h2c_valid,
    input logic h2c_ready,
    output logic [2:0] h2c_slot,
    output frame_tag_t h2c_tag,
    output logic [31:0] h2c_length, h2c_span,
    output logic [63:0] h2c_base, h2c_address,
    input logic h2c_terminal_valid,
    output logic h2c_terminal_ready,
    input logic [2:0] h2c_terminal_slot, h2c_terminal_status,
    input frame_tag_t h2c_terminal_tag,
    input logic h2c_drained
);
    typedef struct packed {
        logic [2:0] slot;
        frame_tag_t tag;
    } owner_t;
    typedef struct packed {
        owner_t owner;
        logic [31:0] length, span;
        logic [63:0] base;
    } descriptor_t;
    typedef struct packed {
        logic commit;
        owner_t owner;
        logic [31:0] length;
    } notice_t;
    typedef struct packed {
        logic accepted;
        logic [63:0] address;
    } reply_t;
    typedef enum logic [3:0] {
        B_REARM, B_IDLE, B_CALCULATE, B_VALIDATE, B_START, B_WAIT, B_REPLY, B_WAIT_LOW, B_REJECT
    } bar_phase_t;
    typedef enum logic [2:0] {
        W_IDLE, W_RESERVE, W_BAR, W_OFFER, W_TERMINAL, W_DRAIN, W_COMMIT
    } work_phase_t;
    bar_phase_t bar_phase;
    work_phase_t work_phase;
    descriptor_t offered, bar_saved, descriptor;
    owner_t control_owner;
    logic control_reserved, bar_accepted;
    logic control_protocol_fault, pcie_protocol_fault;
    (* preserve, dont_retime *) logic stop_captured;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    (* preserve, ASYNC_REG = "TRUE" *)
    logic [1:0] control_stop_sync, pcie_stop_sync;

    wire debt_after_dispatch = work_phase == W_COMMIT && !h2c_drained;
    // Capture even a sub-cycle fault, then inhibit handshakes locally.
    // The mixed-clock event drives only this asynchronous set input.
    // Coordinated reset must include a PCIe edge before it is released.
    wire stop_event = reset_n && (control_cancel || pcie_cancel || h2c_quarantined ||
                                  control_protocol_fault || pcie_protocol_fault || debt_after_dispatch);
    always_ff @(posedge pcie_clk or posedge stop_event) begin
        if (stop_event) stop_captured <= 1'b1;
        else if (!reset_n) stop_captured <= 1'b0;
    end
    // Both domains use their second synchronizer stage as a local stop.
    // Transaction registers keep their data while handshakes are blocked.
    always_ff @(posedge control_clk or negedge reset_n) begin
        if (!reset_n) control_stop_sync <= '0;
        else control_stop_sync <= {control_stop_sync[0], stop_captured};
    end
    always_ff @(posedge pcie_clk or negedge reset_n) begin
        if (!reset_n) pcie_stop_sync <= '0;
        else pcie_stop_sync <= {pcie_stop_sync[0], stop_captured};
    end

    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] control_reset = 0, pcie_reset = 0;
    always_ff @(posedge control_clk or negedge reset_n)
        if (!reset_n) control_reset <= 0;
        else control_reset <= {control_reset[0], 1'b1};
    always_ff @(posedge pcie_clk or negedge reset_n)
        if (!reset_n) pcie_reset <= 0;
        else pcie_reset <= {pcie_reset[0], 1'b1};
    assign control_quarantined = reset_n && control_stop_sync[1];
    assign pcie_quarantined = reset_n && pcie_stop_sync[1];

    assign offered = '{{upload_slot, upload_tag}, upload_length, upload_span, upload_base};
    logic [32:0] padded, span_end_low;
    logic shape_basic, base_high_max, can_start_saved, shape_saved;
    wire at_top = base_high_max && span_end_low[32];
    wire end_low_zero = span_end_low[31:0] == 0;
    wire shape_ok = shape_basic && {1'b0,bar_saved.span} >= padded &&
                    (!at_top || (end_low_zero && {1'b0,bar_saved.span} != padded));
    wire check_bar_shape = bar_phase == B_START || bar_phase == B_REJECT;
    wire held_bar = bar_phase == B_CALCULATE || bar_phase == B_VALIDATE || check_bar_shape ||
                    bar_phase == B_WAIT || bar_phase == B_REPLY;
    // The in-board BAR writes fields only in EDIT and locks them from GO
    // through reply pop. Keep the full offer comparison for other callers.
    logic bad_initial_offer, changed_fields;
    if (BAR_FIELDS_LOCKED_WHILE_VALID) begin : locked_bar
        assign bad_initial_offer = 1'b0;
        assign changed_fields = 1'b0;
    end else begin : generic_bar
        wire [32:0] live_padded = ({1'b0,upload_length} + 33'd31) & ~33'd31;
        wire [64:0] live_span_end = {1'b0,upload_base} + {33'd0,upload_span};
        wire [64:0] live_payload_end = {1'b0,upload_base} + {32'd0,live_padded};
        wire live_shape_ok = upload_slot < 6 && upload_length >= 36 &&
                             upload_length <= 32'h003f_ff80 && upload_base != 0 &&
                             upload_base[4:0] == 0 && {1'b0,upload_span} >= live_padded &&
                             live_span_end <= 65'h1_0000_0000_0000_0000 && !live_payload_end[64];
        assign bad_initial_offer = bar_phase == B_IDLE && upload_valid && !live_shape_ok;
        assign changed_fields = offered != bar_saved;
    end
    wire bad_offer = bad_initial_offer || (check_bar_shape && !shape_saved) ||
                     (held_bar && (!upload_valid || changed_fields)) ||
                     (bar_phase == B_WAIT_LOW && upload_valid && changed_fields);
    wire live_terminal_owner = h2c_terminal_slot == descriptor.owner.slot &&
                               h2c_terminal_tag == descriptor.owner.tag;
    logic terminal_owner_matches;
    if (NATIVE_TERMINAL_OWNER_STABLE) begin : staged_terminal_owner
        // The fitted native sender captures the owner before CHECK and
        // holds it through OFFER and ACTIVE. The bridge keeps its descriptor
        // until retirement. Compare these owners before terminal valid.
        (* preserve, dont_retime *) logic owner_matches_q;
        always_ff @(posedge pcie_clk) owner_matches_q <= live_terminal_owner;
        assign terminal_owner_matches = owner_matches_q;
`ifndef SYNTHESIS
        always @(posedge pcie_clk)
            if (pcie_reset[1] && h2c_terminal_valid &&
                (work_phase == W_TERMINAL || work_phase == W_DRAIN))
                assert (owner_matches_q == live_terminal_owner);
`endif
    end else begin : live_terminal
        assign terminal_owner_matches = live_terminal_owner;
    end
    wire terminal_matches = terminal_owner_matches && h2c_terminal_status == 0;
    wire bad_terminal = h2c_terminal_valid &&
        (!terminal_matches || (work_phase != W_TERMINAL && work_phase != W_DRAIN));
    wire pcie_live = pcie_reset[1] && !pcie_quarantined && !bad_offer;
    wire pcie_allow = pcie_live && !bad_terminal;
    // A terminal is out of order in the reserve, offer and commit phases.
    // Block those handshakes on its presence without comparing owner data.
    wire no_terminal = pcie_live && !h2c_terminal_valid;

    logic request_ready, request_valid, target_ready, response_valid, response_ready, target_response_ready;
    logic response_pending;
    notice_t notice, control_notice;
    reply_t response, control_reply;
    // An eligible BAR observed W_IDLE and cannot dispatch until B_START.
    // A terminal in that phase is out of order regardless of its owner.
    // The private rejection phase can overlap the previous owner's terminal.
    wire start = no_terminal && bar_phase == B_START;
    wire start_reserve = start && can_start_saved && work_phase == W_IDLE && h2c_drained;
`ifndef SYNTHESIS
    always @(posedge pcie_clk)
        if (pcie_reset[1] && bar_phase == B_START)
            assert (can_start_saved && work_phase == W_IDLE);
`endif
    wire start_commit = no_terminal && work_phase == W_DRAIN && h2c_drained;
    assign notice = '{work_phase != W_IDLE, descriptor.owner, descriptor.length};
    wire take_reserve_request = start_reserve && request_ready;
    wire take_commit_request = start_commit && request_ready;
    wire take_reserve_reply = no_terminal && response_valid && work_phase == W_RESERVE;
    wire take_commit_reply = no_terminal && response_valid && work_phase == W_COMMIT;
    assign response_ready = take_reserve_reply || take_commit_reply;

    assign upload_ready = pcie_allow && bar_phase == B_REPLY;
    assign upload_accepted = upload_ready && bar_accepted;
    assign upload_idle = no_terminal && work_phase == W_IDLE && bar_phase == B_IDLE && h2c_drained;
    wire take_bar = upload_valid && upload_ready;

    // h2c_ready does not participate in the BAR reservation transaction.
    // The H2C command remains held until its independent PCIe handshake.
    assign h2c_valid = no_terminal && work_phase == W_OFFER;
    assign h2c_slot = descriptor.owner.slot;
    assign h2c_tag = descriptor.owner.tag;
    assign h2c_length = descriptor.length;
    assign h2c_span = descriptor.span;
    assign h2c_base = descriptor.base;
    assign h2c_terminal_ready = pcie_live && work_phase == W_TERMINAL &&
                                (!h2c_terminal_valid || terminal_matches);

    logic valid_slot_map;
    logic [63:0] mapped_packet;
    p4_codec_slot_map packet_map (
        .slot(control_notice.owner.slot[2:1]), .valid(valid_slot_map), .packet(mapped_packet),
        .scratch_y(), .scratch_uv(), .encoded()
    );
    wire [63:0] expected_input = mapped_packet +
                                (control_notice.owner.slot[0] ? 64'h0400_0000 : 64'd0);
    wire wrong_reserve = control_reserved || !valid_slot_map ||
                         (can_reserve && (control_notice.owner.slot != in_slot || in_addr != expected_input));
    wire wrong_commit = !control_reserved || control_notice.owner != control_owner;
    wire control_bad = request_valid && (control_notice.commit ? wrong_commit : wrong_reserve);
    wire control_allow = control_reset[1] && !control_quarantined && !control_bad;

    assign in_tag = control_notice.owner.tag;
    assign in_bytes = control_notice.length;
    assign reserve = control_allow && request_valid && !control_notice.commit && can_reserve;
    assign uploaded = control_allow && request_valid && control_notice.commit;
    assign uploaded_slot = control_notice.owner.slot;
    assign uploaded_tag = control_notice.owner.tag;
    assign target_ready = control_allow && (!control_notice.commit || commit_ok);
    wire take_control = request_valid && target_ready;

    hawkeye_transaction_cdc #(.REQUEST_WIDTH($bits(notice_t)), .RESPONSE_WIDTH($bits(reply_t)),
        .CAPTURE_REQUEST_WHEN_READY(1'b1)) control_link (
        .source_clk(pcie_clk), .target_clk(control_clk), .reset_n,
        .source_request_valid(start_reserve || start_commit), .source_request_ready(request_ready),
        .source_request(notice), .source_response_valid(response_valid),
        .source_response_ready(response_ready), .source_response(response),
        .target_request_valid(request_valid), .target_request_ready(target_ready),
        .target_request(control_notice), .target_response_valid(control_allow && response_pending),
        .target_response_ready, .target_response(control_reply)
    );

    always_ff @(posedge control_clk or negedge control_reset[1]) begin
        if (!control_reset[1]) begin
            control_reserved <= 0;
            control_owner <= '0;
            control_reply <= '0;
            response_pending <= 0;
            control_protocol_fault <= 0;
        end else begin
            if (control_bad) control_protocol_fault <= 1;
            if (control_allow) begin
                if (target_response_ready) response_pending <= 0;
                if (take_control) begin
                    response_pending <= 1;
                    control_reply <= '{control_notice.commit || reserve, reserve ? in_addr : 64'd0};
                    if (reserve) begin
                        control_owner <= control_notice.owner;
                        control_reserved <= 1;
                    end
                    if (uploaded) control_reserved <= 0;
                end
            end
        end
    end

    // Capture privately before using geometry to admit a reservation.
    // Fabric visibility still starts on the original owner handshakes.
    always_ff @(posedge pcie_clk or negedge pcie_reset[1]) begin
        if (!pcie_reset[1]) begin
            bar_saved <= '0;
            descriptor <= '0;
            h2c_address <= 0;
        end else begin
            if (bar_phase == B_IDLE && upload_valid) bar_saved <= offered;
            if (bar_phase == B_CALCULATE && work_phase == W_IDLE) descriptor <= bar_saved;
            if (work_phase == W_RESERVE && response_valid) h2c_address <= response.address;
        end
    end

    always_ff @(posedge pcie_clk) begin
        if (bar_phase == B_IDLE && upload_valid)
            can_start_saved <= work_phase == W_IDLE && h2c_drained;
        if (bar_phase == B_CALCULATE) begin
            padded <= ({1'b0,bar_saved.length} + 33'd31) & ~33'd31;
            span_end_low <= {1'b0,bar_saved.base[31:0]} + {1'b0,bar_saved.span};
            shape_basic <= bar_saved.owner.slot < 6 && bar_saved.length >= 36 &&
                           bar_saved.length <= 32'h003f_ff80 &&
                           bar_saved.base != 0 && bar_saved.base[4:0] == 0;
            base_high_max <= &bar_saved.base[63:32];
        end
        if (bar_phase == B_VALIDATE) shape_saved <= shape_ok;
    end

    always_ff @(posedge pcie_clk or negedge pcie_reset[1]) begin
        if (!pcie_reset[1]) begin
            bar_phase <= B_REARM;
            work_phase <= W_IDLE;
            bar_accepted <= 0;
            pcie_protocol_fault <= 0;
        end else begin
            if (bad_terminal || bad_offer) pcie_protocol_fault <= 1;
            case (bar_phase)
                B_REARM: if (pcie_allow && !upload_valid) bar_phase <= B_IDLE;
                B_IDLE: if (pcie_allow && upload_valid) bar_phase <= B_CALCULATE;
                B_CALCULATE: if (pcie_allow) bar_phase <= B_VALIDATE;
                B_VALIDATE: if (can_start_saved) begin
                    if (no_terminal) bar_phase <= B_START;
                end else if (pcie_allow) bar_phase <= B_REJECT;
                B_REJECT: if (pcie_allow) begin
                    bar_accepted <= 0;
                    bar_phase <= B_REPLY;
                end
                B_START: if (take_reserve_request) bar_phase <= B_WAIT;
                else if (start && !start_reserve) begin
                    bar_accepted <= 0;
                    bar_phase <= B_REPLY;
                end
                B_WAIT: if (take_reserve_reply) begin
                    bar_accepted <= response.accepted;
                    bar_phase <= B_REPLY;
                end
                B_REPLY: if (take_bar) bar_phase <= B_WAIT_LOW;
                B_WAIT_LOW: if (pcie_allow && !upload_valid) bar_phase <= B_IDLE;
                default: pcie_protocol_fault <= 1;
            endcase

            case (work_phase)
                W_IDLE: if (take_reserve_request) work_phase <= W_RESERVE;
                W_RESERVE: if (take_reserve_reply)
                    work_phase <= response.accepted ? W_BAR : W_IDLE;
                W_BAR: if (take_bar) work_phase <= W_OFFER;
                W_OFFER: if (h2c_valid && h2c_ready) work_phase <= W_TERMINAL;
                W_TERMINAL: if (h2c_terminal_valid && h2c_terminal_ready) work_phase <= W_DRAIN;
                W_DRAIN: if (take_commit_request) work_phase <= W_COMMIT;
                W_COMMIT: if (take_commit_reply) begin
                    if (response.accepted) work_phase <= W_IDLE;
                    else pcie_protocol_fault <= 1;
                end
                default: pcie_protocol_fault <= 1;
            endcase
        end
    end
endmodule
