// Native H2C and C2H PCIe engines for six ordered M6 owner slots.
module m6_native import hawkeye_frame_pkg::*; import hawkeye_mem_pkg::*; #(
    parameter int H2C_READ_TAGS = 16,
    parameter bit RX_PAYLOAD_CAPTURED = 1,
    parameter bit USE_REQUESTER_CHANGE = 0,
    parameter bit M6_MAILBOX_SAMPLERS = 0
) (
    input logic core_clk, memory_clk, reset_n,
    input logic link_ready, bus_master, config_valid, bank_admit, abort,
    input logic h2c_mailbox_up, close_complete, park_ready,
    input logic park_request, resume_request,
    output logic parked, saw_master_off,
    input logic [15:0] requester_id, requester_id_next,
    input logic requester_id_changing, requester_id_pending,

    input logic h2c_valid,
    output logic h2c_ready,
    input logic [2:0] h2c_slot,
    input frame_tag_t h2c_tag,
    input logic [31:0] h2c_length, h2c_span,
    input logic [63:0] h2c_base, h2c_address,
    output logic h2c_terminal_valid,
    input logic h2c_terminal_ready,
    output logic [2:0] h2c_terminal_slot, h2c_terminal_status,
    output frame_tag_t h2c_terminal_tag,
    output logic h2c_drained, h2c_quarantined,

    input logic copy_valid,
    output logic copy_ready,
    input logic [2:0] copy_slot,
    input frame_tag_t copy_tag,
    input logic [63:0] copy_source, copy_host_base,
    input logic [31:0] copy_length, copy_host_span, copy_cookie,
    input logic [27:0] copy_marker_lines,
    output logic terminal_valid,
    input logic terminal_ready,
    output logic [2:0] terminal_slot, terminal_status,
    output frame_tag_t terminal_tag,
    output logic [31:0] terminal_cookie,
    output logic copy_drained, copy_quarantined, native_fault,

    input logic rx_valid, rx_sop, rx_eop, rx_error,
    input logic [255:0] rx_tlp,
    input logic hip_tx_ready, x1_posted_pending, x1_fault,
    output wire x1_dma_permit,
    output logic hip_tx_valid, hip_tx_sop, hip_tx_eop,
    output logic [1:0] hip_tx_empty,
    output logic [255:0] hip_tx_tlp,
    input logic legacy_valid, legacy_sop, legacy_eop,
    input logic [1:0] legacy_empty,
    input logic [255:0] legacy_tlp,
    output logic legacy_issue,

    output mem_request_t upload_request, download_request,
    input mem_response_t upload_response, download_response
);
    typedef enum logic [2:0] {EMPTY, CHECK, OFFER, ACTIVE, RETIRING} phase_t;
    typedef struct packed {
        logic [2:0] slot;
        frame_tag_t tag;
        logic [31:0] length, span;
        logic [63:0] host_base, address;
    } descriptor_t;
    localparam logic [6:0] H2C_WRITE_ID = 7'h7e;
    localparam logic [6:0] C2H_READ_ID = 7'h7d;
    localparam logic [63:0] LANE_STRIDE = 64'h0400_0000;

    phase_t upload_phase, copy_phase;
    descriptor_t upload_desc, copy_desc;
    logic [31:0] saved_cookie;
    logic [27:0] saved_marker_lines;

    logic upload_engine_ready, upload_engine_held, upload_engine_done, upload_engine_fault;
    logic copy_engine_ready, copy_engine_held, copy_engine_done, copy_engine_fault;
    logic upload_read_valid, upload_read_offer, upload_read_issue;
    logic copy_tx_valid, copy_tx_sop, copy_tx_eop, copy_tx_offer, copy_tx_issue, copy_tx_in_flight;
    logic [1:0] copy_tx_empty;
    logic [255:0] upload_read_tlp, copy_tx_tlp;
    logic upload_fault, copy_fault, session_armed, session_fault;
    logic [15:0] session_requester;
    logic [3:0] writes_pending;
    logic [4:0] reads_remaining;
    logic [6:0] saved_read_id;
    mem_request_t upload_core_request, upload_addressed, copy_core_request, copy_addressed;
    mem_response_t upload_core_response, copy_core_response, copy_cdc_response;

    // A failed session cannot re-admit. Quarantine outputs are backed by
    // state, keeping a board interlock fed from native_fault free of feedback.
    // A cleanly closed session cannot transfer again. A later BME clear
    // is expected only in this terminal state. Keep checking link, config,
    // requester, response debt, posted writes and interlock health.
    logic session_closed;
    // Park is reversible. Terminal CLOSE, fault and reset are not.
    wire stopped = session_closed || parked;
    logic park_poll, wake_poll;
    wire status_poll;
    wire host_online = link_ready && bus_master && config_valid;
    wire admitted = reset_n && host_online && bank_admit && !abort;
    assign h2c_quarantined = upload_fault || upload_engine_fault || session_fault;
    assign copy_quarantined = copy_fault || copy_engine_fault || session_fault;
    assign native_fault = h2c_quarantined || copy_quarantined || x1_fault;
    // Keep link/admission separate from the bus-master and configuration
    // inputs the engines already apply. The engine's TX valid includes all
    // three qualifiers and requester identity.
    wire dma_link = reset_n && link_ready && bank_admit && !abort && !native_fault;
    wire enable = dma_link && bus_master && config_valid && !stopped;
    // The fitted M6 HIP supplies independent captures of the same
    // mailbox-up term. That term already implies the same-edge link sample.
    wire h2c_reset_up = M6_MAILBOX_SAMPLERS ? h2c_mailbox_up : reset_n;
    wire h2c_link_up = M6_MAILBOX_SAMPLERS ? h2c_mailbox_up : reset_n && link_ready;
    wire h2c_admitted = h2c_link_up && bank_admit && !abort && bus_master && config_valid;
    wire h2c_dma_link = h2c_link_up && bank_admit && !abort && !native_fault;
    wire h2c_enabled = h2c_dma_link && bus_master && config_valid && !stopped;
    // The HIP predicts its next routing ID before the active edge. Stop new
    // offers and terminal acceptance on that edge, even if the engines still
    // see their preceding registered RID match. Freeze the ID for the session.
    wire requester_unchanged = USE_REQUESTER_CHANGE ?
                               !requester_id_changing : requester_id_next == requester_id;
    wire requester_owned = !session_armed || requester_id == session_requester;
    wire requester_confirmed = requester_unchanged && requester_owned;
    // Hold new commands, AR, TX and both terminal handshakes on a possible
    // change. The confirmed pair alone can invalidate an otherwise good ID.
    wire requester_stable = requester_owned &&
                            (USE_REQUESTER_CHANGE ? !requester_id_pending : requester_unchanged);
    // With the sideband active a changing RID is blocked before issue and
    // session_fault disables both engines on the following edge. Match the
    // live ID locally so neither engine needs the combinational forecast.
    wire [15:0] engine_requester = USE_REQUESTER_CHANGE ? requester_id : requester_id_next;
    wire schedule_io = enable && requester_stable;
    // Recheck the live session at the serializer after any packet buffering.
    assign x1_dma_permit = enable && requester_confirmed && session_armed;
    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) begin
            session_armed <= 0;
            session_closed <= 0;
            parked <= 0;
            park_poll <= 0;
            wake_poll <= 0;
            saw_master_off <= 0;
            session_fault <= 0;
            session_requester <= 0;
        end else begin
            if (!session_armed && admitted && requester_confirmed) begin
                session_armed <= 1;
                session_requester <= requester_id;
            end
            if (parked && !bus_master) saw_master_off <= 1;
            // A zero-gap x1 read can arrive on the command edge. Retain
            // only a fully qualified command for exactly the next cycle.
            // Recheck all gates and the aligned read payload before use.
            park_poll <= 0;
            wake_poll <= 0;
            // The hardware sequence and requester are never reset by park.
            // A wake needs an explicit command following an observed BME cycle.
            if (session_armed && admitted && requester_confirmed && requester_stable &&
                !native_fault && !session_closed && park_ready && h2c_drained &&
                copy_drained && !h2c_valid && !copy_valid) begin
                if (rx_valid) begin
                    park_poll <= park_request && !parked;
                    wake_poll <= resume_request && parked && saw_master_off;
                end else if ((park_request || (park_poll && status_poll)) && !parked) begin
                    parked <= 1;
                    saw_master_off <= 0;
                end else if ((resume_request || (wake_poll && status_poll)) && parked && saw_master_off) begin
                    parked <= 0;
                    saw_master_off <= 0;
                end
            end
            if (session_armed && admitted && requester_confirmed && close_complete &&
                h2c_drained && copy_drained && !h2c_valid && !copy_valid)
                session_closed <= 1;
            if (session_armed && (!requester_confirmed || !link_ready || !config_valid ||
                !bank_admit || abort || (!bus_master && !stopped) ||
                (stopped && (h2c_valid || copy_valid))))
                session_fault <= 1;
        end
    end

    // The existing shared HIP input can already have its data and framing
    // registered one edge ahead of this module's sampled valid.
    logic rx_sample_valid, rx_sample_enabled, rx_sample_sop, rx_sample_eop, rx_sample_error;
    logic [255:0] rx_sample_tlp;
    // Only a single-dword, full-enable memory read of BAR0 status.
    assign status_poll = rx_sample_valid && rx_sample_enabled && rx_sample_sop &&
                         rx_sample_eop && !rx_sample_error && rx_sample_tlp[31:24]==0 &&
                         rx_sample_tlp[15:14]==0 && rx_sample_tlp[9:0]==1 &&
                         rx_sample_tlp[39:32]==8'h0f && rx_sample_tlp[75:64]==12'h9f8;
    always_ff @(posedge core_clk) begin
        rx_sample_valid <= rx_valid;
        rx_sample_enabled <= reset_n;
    end
    if (RX_PAYLOAD_CAPTURED) begin : shared_rx
        assign {rx_sample_sop, rx_sample_eop, rx_sample_error, rx_sample_tlp} =
            {rx_sop, rx_eop, rx_error, rx_tlp};
    end else begin : captured_rx
        always_ff @(posedge core_clk)
            {rx_sample_sop, rx_sample_eop, rx_sample_error, rx_sample_tlp} <=
            {rx_sop, rx_eop, rx_error, rx_tlp};
    end

    // Capture the command and validate it before driving either engine.
    // Both lane-local engines retain the same three-slot address maps.
    logic upload_map_valid, copy_map_valid;
    logic [63:0] upload_aperture, copy_aperture;
    p4_codec_slot_map upload_map (
        .slot(upload_desc.slot[2:1]), .valid(upload_map_valid), .packet(upload_aperture),
        .scratch_y(), .scratch_uv(), .encoded()
    );
    p4_codec_slot_map copy_map (
        .slot(copy_desc.slot[2:1]), .valid(copy_map_valid), .packet(),
        .scratch_y(), .scratch_uv(), .encoded(copy_aperture)
    );
    wire [63:0] expected_upload =
        upload_aperture + (upload_desc.slot[0] ? LANE_STRIDE : 64'd0);
    wire [63:0] expected_copy =
        copy_aperture + (copy_desc.slot[0] ? LANE_STRIDE : 64'd0);
    // Sample the length comparison alongside the descriptor. Only CHECK
    // can consume these private bits after the EMPTY command handshake.
    logic upload_extent_ok, copy_marker_match;
    always_ff @(posedge core_clk) begin
        if (upload_phase == EMPTY)
            upload_extent_ok <= h2c_length >= 36 && h2c_length <= 32'h003f_ff80;
        if (copy_phase == EMPTY)
            copy_marker_match <= copy_marker_lines == ({1'b0, copy_length[31:5]} + 28'(|copy_length[4:0]));
    end
    wire upload_desc_ok = upload_map_valid && upload_desc.address == expected_upload && upload_extent_ok;
    wire copy_desc_ok = copy_map_valid && copy_desc.address == expected_copy && saved_cookie != 0 && copy_marker_match &&
                        copy_desc.length != 0 && copy_desc.length <= 32'h004c_0000;

    // Count the real accepted PCIe-side CDC handshakes, independently of
    // each engine's terminal. An exact B retires a crossed AW/W pair and an
    // exact final R retires the read burst. No subsequent owner can inherit debt.
    wire take_aw = upload_core_request.awvalid && upload_core_response.awready;
    wire take_w = upload_core_request.wvalid && upload_core_response.wready;
    wire take_write = take_aw && take_w;
    wire take_b = upload_core_request.bready && upload_core_response.bvalid;
    wire bad_b = upload_core_response.bvalid &&
                 (writes_pending == 0 || upload_core_response.bid != H2C_WRITE_ID || upload_core_response.bresp != 0);
    wire take_ar = copy_addressed.arvalid && copy_cdc_response.arready;
    wire take_r = copy_addressed.rready && copy_cdc_response.rvalid;
    wire bad_r = copy_cdc_response.rvalid &&
                 (reads_remaining == 0 || copy_cdc_response.rid != saved_read_id ||
                  copy_cdc_response.rresp != 0 || copy_cdc_response.rlast != (reads_remaining == 1));
    wire writes_retired = writes_pending == 0 && !upload_core_response.bvalid;
    wire reads_retired = reads_remaining == 0 && !copy_cdc_response.rvalid;
    wire write_path_empty = writes_retired && !take_write;
    wire read_path_empty = reads_retired && !take_ar;

    // These conditions already include EMPTY and the idle engine below.
    // A new memory request can be issued only by an active engine. Keep
    // direct handshake checks on RETIRING and all response-debt checks.
`ifndef SYNTHESIS
    always @(posedge core_clk) if (reset_n) begin
        if (M6_MAILBOX_SAMPLERS) assert (h2c_mailbox_up && link_ready);
        assert (!upload_read_valid || enable);
        if (upload_phase == EMPTY && !upload_engine_held)
            assert (!take_write && !upload_read_issue);
        if (copy_phase == EMPTY && !copy_engine_held) assert (!take_ar);
    end
`endif

    // Drained describes existing ownership, not permission for a new
    // command. Do not turn an unconfirmed sample into false debt during
    // commit, ACK or release of an already completed transfer.
    wire h2c_retirement_enabled = h2c_dma_link && config_valid && (bus_master || stopped) && (USE_REQUESTER_CHANGE ? requester_owned : requester_stable);
    assign h2c_drained = h2c_retirement_enabled && upload_phase == EMPTY && !upload_engine_held &&
                         writes_retired && !upload_read_offer;
    // In the integrated HIP, requester_id_next is the exact ID captured on
    // this edge while the sampled mailbox reset is up. A session can arm
    // only with an unchanged ID. Precompute only the C2H publication checks;
    // the session guard and new DMA issues still use live requester evidence.
    logic copy_requester_owned, copy_requester_stable;
    if (USE_REQUESTER_CHANGE && M6_MAILBOX_SAMPLERS) begin : staged_copy_requester
        (* preserve, dont_retime *) logic next_owner_matches;
        always_ff @(posedge core_clk or negedge reset_n) begin
            if (!reset_n) next_owner_matches <= 1'b1;
            else next_owner_matches <= !session_armed || requester_id_next == session_requester;
        end
        assign copy_requester_owned = next_owner_matches;
        assign copy_requester_stable = next_owner_matches && !requester_id_pending;
    end else begin : live_copy_requester
        assign copy_requester_owned = USE_REQUESTER_CHANGE ? requester_owned : requester_stable;
        assign copy_requester_stable = requester_stable;
    end
    // Link loss remains a same-cycle veto. Keep the PCIe link capture off
    // the shared DMA enable cone on the longer path to the BAR credits.
    (* keep *) wire copy_idle_without_link = reset_n && bank_admit && !abort && !native_fault &&
        (bus_master || stopped) && config_valid && copy_requester_owned &&
        copy_phase == EMPTY && !copy_engine_held && reads_retired && !copy_tx_offer && !copy_tx_in_flight;
    assign copy_drained = link_ready && copy_idle_without_link && !x1_posted_pending;
    assign h2c_ready = h2c_drained && requester_stable && !stopped;
    assign copy_ready = copy_drained && requester_stable && !stopped;
    wire take_upload = h2c_valid && h2c_ready;
    wire take_copy = copy_valid && copy_ready;

    assign h2c_terminal_valid = h2c_reset_up && requester_stable && upload_phase == ACTIVE && upload_engine_done;
    assign h2c_terminal_slot = upload_desc.slot;
    assign h2c_terminal_tag = upload_desc.tag;
    wire upload_done_take = h2c_terminal_valid && h2c_terminal_ready && h2c_admitted;
    // The marker must cross the physical EOP before terminal publication.
    assign terminal_valid = x1_dma_permit && !x1_posted_pending && !copy_tx_in_flight && copy_requester_stable && copy_phase == ACTIVE && copy_engine_done;
    assign terminal_slot = copy_desc.slot;
    assign terminal_tag = copy_desc.tag;
    assign terminal_cookie = saved_cookie;
    wire copy_done_take = terminal_valid && terminal_ready && admitted;

    wire launch_upload = h2c_enabled && requester_stable && upload_phase == OFFER;
    wire launch_copy = schedule_io && copy_phase == OFFER;
    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) begin
            upload_phase <= EMPTY;
            copy_phase <= EMPTY;
            upload_desc <= '0;
            copy_desc <= '0;
            saved_cookie <= 0;
            saved_marker_lines <= 0;
            upload_fault <= 0;
            copy_fault <= 0;
            writes_pending <= 0;
            reads_remaining <= 0;
            saved_read_id <= 0;
            copy_tx_in_flight <= 0;
        end else begin
            if (take_aw != take_w || bad_b || (take_write && !take_b && writes_pending == 4'hf) ||
                (upload_engine_done && h2c_terminal_status != 0))
                upload_fault <= 1;
            if (bad_r || (take_ar && (reads_remaining != 0 || copy_addressed.arlen[7:4] != 0 ||
                                    copy_addressed.arid != C2H_READ_ID)) ||
                (copy_engine_done && terminal_status != 0))
                copy_fault <= 1;

            case ({take_write, take_b})
                2'b10: if (writes_pending != 4'hf) writes_pending <= writes_pending + 1'b1;
                2'b01: if (writes_pending != 0) writes_pending <= writes_pending - 1'b1;
                default: begin end
            endcase
            if (reads_remaining == 0) saved_read_id <= copy_addressed.arid;
            if (take_ar) begin
                reads_remaining <= {1'b0, copy_addressed.arlen[3:0]} + 5'd1;
            end else if (take_r && reads_remaining != 0) begin
                reads_remaining <= reads_remaining - 1'b1;
            end
            copy_tx_in_flight <= copy_tx_issue;

            case (upload_phase)
                // The phase, not the private sample, owns the descriptor.
                // Freeze these words at the original accepted edge.
                EMPTY: begin
                    upload_desc <= '{h2c_slot, h2c_tag, h2c_length, h2c_span, h2c_base, h2c_address};
                    if (take_upload) upload_phase <= CHECK;
                end
                CHECK: if (upload_desc_ok) upload_phase <= OFFER;
                       else upload_fault <= 1;
                OFFER: if (launch_upload && upload_engine_ready) upload_phase <= ACTIVE;
                ACTIVE: if (upload_done_take) upload_phase <= RETIRING;
                RETIRING: if (write_path_empty && !upload_engine_held && !upload_read_offer)
                    upload_phase <= EMPTY;
                default: upload_fault <= 1;
            endcase
            case (copy_phase)
                // The phase, not the private sample, owns the descriptor.
                // Freeze these words at the original accepted edge.
                EMPTY: begin
                    copy_desc <= '{copy_slot, copy_tag, copy_length, copy_host_span, copy_host_base, copy_source};
                    saved_cookie <= copy_cookie;
                    saved_marker_lines <= copy_marker_lines;
                    if (take_copy) copy_phase <= CHECK;
                end
                CHECK: if (copy_desc_ok) copy_phase <= OFFER;
                       else copy_fault <= 1;
                OFFER: if (launch_copy && copy_engine_ready) copy_phase <= ACTIVE;
                ACTIVE: if (copy_done_take) copy_phase <= RETIRING;
                RETIRING: if (read_path_empty && !copy_engine_held && !copy_tx_offer && !copy_tx_in_flight)
                    copy_phase <= EMPTY;
                default: copy_fault <= 1;
            endcase
        end
    end

    // Bank A remains a single memory bank. The lane bit is placed above
    // every local address aperture before the command crosses into Bank A.
    always_comb begin
        upload_addressed = upload_core_request;
        upload_addressed.awaddr[26] = upload_desc.slot[0];
        copy_addressed = copy_core_request;
        copy_addressed.araddr[26] = copy_desc.slot[0];
        copy_addressed.arvalid = copy_core_request.arvalid && schedule_io;
        copy_core_response = copy_cdc_response;
        copy_core_response.arready = copy_cdc_response.arready && schedule_io;
    end

    hawkeye_dma_h2c_overlap39 #(
        .DUAL_SLOT(1), .SLOT_COUNT(3), .READ_TAGS(H2C_READ_TAGS), .RECEIVE_TIMEOUT(16384),
        .REGISTER_RID_MATCH(1), .SPECULATE_HEADER_COUNT(1), .REGISTER_READ_LENGTHS(1)
    ) upload_engine (
        .clk(core_clk), .reset_n, .link_up(h2c_dma_link), .bus_master, .config_valid,
        .requester_id, .requester_id_next(engine_requester), .cmd_valid(launch_upload), .slot_granted(launch_upload),
        .cmd_ready(upload_engine_ready), .slot_held(upload_engine_held), .cmd_bank(1'b0),
        .cmd_slot(upload_desc.slot[2:1]), .cmd_host_base(upload_desc.host_base),
        .cmd_host_span(upload_desc.span), .cmd_length(upload_desc.length),
        .read_valid(upload_read_valid), .read_offer(upload_read_offer),
        .read_issue(upload_read_issue), .read_tlp(upload_read_tlp),
        .rx_valid(rx_sample_valid && rx_sample_enabled), .rx_sop(rx_sample_sop), .rx_eop(rx_sample_eop),
        .rx_error(rx_sample_error), .rx_tlp(rx_sample_tlp),
        .mem_bank(), .mem_request(upload_core_request), .mem_response(upload_core_response),
        .done_valid(upload_engine_done), .quarantine(upload_engine_fault),
        .done_ready(upload_done_take), .status(h2c_terminal_status)
    );
    hawkeye_dma_write_cdc #(.CHECK_FIXED_ID(1'b1), .FIXED_ID(H2C_WRITE_ID), .CORE_WRITE_STAGE(1'b1)) upload_cdc (
        .core_clk, .memory_clk, .reset_n, .core_request(upload_addressed), .core_response(upload_core_response),
        .memory_request(upload_request), .memory_response(upload_response)
    );

    hawkeye_dma_c2h #(
        .DUAL_SLOT(1), .THIRD_SLOT(1), .READ_BURST(1), .CHECK_BEFORE_OFFER(1),
        .REGISTER_POST_ADVANCE(1), .QUARANTINING_CDC(1),
        .REGISTER_RID_MATCH(1), .CAPTURED_MARKER_LINES(1), .CAPTURE_OUTSTANDING_ON_STOP(1)
    ) copy_engine (
        .clk(core_clk), .reset_n, .link_up(dma_link), .bus_master, .config_valid,
        .requester_id, .requester_id_next(engine_requester), .cmd_valid(launch_copy), .lease_granted(launch_copy),
        .lease_bank(1'b0), .lease_slot(copy_desc.slot[2:1]), .lease_length(copy_desc.length),
        .lease_marker_lines(saved_marker_lines), .cmd_ready(copy_engine_ready), .lease_held(copy_engine_held),
        .cmd_host_base(copy_desc.host_base), .cmd_host_span(copy_desc.span), .cmd_marker(saved_cookie),
        .mem_bank(), .mem_request(copy_core_request), .mem_response(copy_core_response),
        .tx_valid(copy_tx_valid), .tx_sop(copy_tx_sop), .tx_eop(copy_tx_eop),
        .tx_offer(copy_tx_offer), .tx_issue(copy_tx_issue), .tx_empty(copy_tx_empty), .tx_tlp(copy_tx_tlp),
        .done_valid(copy_engine_done), .quarantine(copy_engine_fault),
        .done_ready(copy_done_take), .status(terminal_status)
    );
    hawkeye_c2h_burst_read_cdc copy_cdc (
        .core_clk, .mem_clk(memory_clk), .reset_n, .core_request(copy_addressed),
        .core_response(copy_cdc_response), .mem_request(download_request), .mem_response(download_response)
    );

    // Offers steer the payload mux even on an offline cycle. Both DMA
    // valid paths and the issue arbiter still use the live stop conditions.
    // Legacy SOP has priority on idle, and issued locks the owner.
    // Preserve a selected TLP through EOP. A stopped packet is never
    // replaced mid-TLP, while a free transmitter can still serve legacy BARs.
    hawkeye_dma_native_tx #(.SAMPLE_IDLE_FRAMING(1'b1)) native_tx (
        .clk(core_clk), .reset_n, .link_ready(M6_MAILBOX_SAMPLERS || link_ready), .hip_tx_ready,
        .legacy_valid, .legacy_sop, .legacy_eop, .legacy_empty, .legacy_tlp, .legacy_issue,
        .h2c_valid(upload_read_valid && requester_stable), .h2c_offer(upload_read_offer),
        .h2c_tlp(upload_read_tlp), .h2c_issue(upload_read_issue),
        .c2h_valid(copy_tx_valid && requester_stable && enable), .c2h_sop(copy_tx_sop), .c2h_eop(copy_tx_eop),
        .c2h_offer(copy_tx_offer), .c2h_empty(copy_tx_empty), .c2h_tlp(copy_tx_tlp),
        .c2h_issue(copy_tx_issue), .hip_tx_valid, .hip_tx_sop, .hip_tx_eop, .hip_tx_empty, .hip_tx_tlp
    );
endmodule
