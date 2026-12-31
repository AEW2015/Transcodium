// PCIe-clock ownership for one ordered copy from the six-slot M6 codec.
module m6_copy_credits
    import hawkeye_frame_pkg::*;
#(
    parameter logic [31:0] FIRST_COOKIE = 32'd1,
    parameter bit STABLE_BAR_DESTINATION = 0,
    parameter bit STAGED_RELEASE_COUNT = 0,
    parameter bit BAR_OWNER_FIELDS_LOCKED = 0,
    parameter bit STAGED_TERMINAL_OWNER = 0
) (
    input logic clk, reset_n,
    input logic interlock_ok, abort,
    input logic [31:0] persona_epoch, stream_epoch,
    input logic fence_valid,
    output logic fence_ready,
    input logic [2:0] fence_slot,
    input frame_tag_t fence_tag,
    input logic [31:0] fence_length,
    input logic [63:0] fence_address,

    input logic host_dest_valid,
    output logic host_dest_ready,
    input logic [2:0] host_dest_slot,
    input frame_tag_t host_dest_tag,
    input logic [63:0] host_dest_base,
    input logic [31:0] host_dest_span,

    output logic copy_valid,
    input logic copy_ready,
    output logic [2:0] copy_slot,
    output frame_tag_t copy_tag,
    output logic [63:0] copy_source, copy_host_base,
    output logic [31:0] copy_length, copy_host_span, copy_cookie,
    output logic [27:0] copy_marker_lines,

    input logic terminal_valid,
    output logic terminal_ready,
    input logic [2:0] terminal_slot, terminal_status,
    input frame_tag_t terminal_tag,
    input logic [31:0] terminal_cookie,
    input logic copy_drained,

    input logic host_ack_valid,
    output logic host_ack_ready, host_ack_accepted,
    input logic [2:0] host_ack_slot,
    input frame_tag_t host_ack_tag,
    input logic [31:0] host_ack_cookie,

    output logic release_valid,
    input logic release_ready,
    output logic [2:0] release_slot,
    output frame_tag_t release_tag,
    output logic busy, quarantined
);
    localparam logic [63:0] LaneStride = 64'h0400_0000;
    localparam logic [31:0] MaxLength = 32'h004c_0000;
    localparam logic [31:0] LastSequence = 32'hffff_ffe0;
    typedef enum logic [2:0] {
        EMPTY, DESTINATION, OFFER_COPY, COPYING, DRAIN, WAIT_ACK, OFFER_RELEASE, QUARANTINE
    } state_t;
    state_t state;

    logic [2:0] expected_slot;
    logic [31:0] expected_sequence, next_cookie, saved_persona, saved_stream;
    logic interlock_armed, locked_epochs, ack_armed;
    logic cookie_advance, cookie_available;
    logic map_valid, epoch_changed, owner_matches, fence_good, dest_good, terminal_good, ack_matches;
    logic present_dest, allow;
    logic [63:0] mapped_address;
    logic [32:0] host_span_end_low;
    logic [32:0] bytes_with_marker;

    p4_codec_slot_map slot_map (
        .slot(fence_slot[2:1]), .valid(map_valid),
        .packet(), .scratch_y(), .scratch_uv(), .encoded(mapped_address)
    );

    assign epoch_changed = locked_epochs &&
        (persona_epoch != saved_persona || stream_epoch != saved_stream);
    assign fence_good = map_valid && fence_slot == expected_slot &&
        fence_tag.persona_epoch == persona_epoch && fence_tag.stream_epoch == stream_epoch &&
        fence_tag.sequence_id == expected_sequence && expected_sequence <= LastSequence &&
        fence_address == mapped_address + (fence_slot[0] ? LaneStride : 64'd0) &&
        fence_length != 0 && fence_length <= MaxLength && cookie_available;
    assign bytes_with_marker = {copy_marker_lines, 5'd4};
    assign host_span_end_low = {1'b0, host_dest_base[31:0]} + {1'b0, host_dest_span};
    wire dest_base_ok = host_dest_base != 0 && host_dest_base[4:0] == 0;
    wire dest_base_high_max = &host_dest_base[63:32];
    wire dest_has_room = {1'b0, host_dest_span} >= bytes_with_marker;
    wire live_owner_matches = host_dest_slot == copy_slot && host_dest_tag == copy_tag;
    if (BAR_OWNER_FIELDS_LOCKED) begin : staged_destination_owner
        logic owner_matches_q;
        // The integrated BAR locks the command fields before GO reaches
        // the owner check. In EMPTY sample the incoming fence owner.
        always_ff @(posedge clk)
            owner_matches_q <= state == EMPTY ?
                (host_dest_slot == fence_slot && host_dest_tag == fence_tag) : live_owner_matches;
        assign owner_matches = owner_matches_q;
`ifndef SYNTHESIS
        always @(posedge clk)
            if (reset_n && state == DESTINATION && host_dest_valid)
                assert (owner_matches_q == live_owner_matches);
`endif
    end else begin : live_destination_owner
        assign owner_matches = live_owner_matches;
    end
    if (STABLE_BAR_DESTINATION) begin : staged_destination
        logic [32:0] span_end_q;
        logic base_ok_q, base_high_max_q, has_room_q;
        // The BAR finishes editing before GO. It checks for an owned head
        // one edge before asserting SEND_DEST, so the address, span and
        // marker length are stable across this independent validation cut.
        always_ff @(posedge clk) begin
            span_end_q <= host_span_end_low;
            base_ok_q <= dest_base_ok;
            base_high_max_q <= dest_base_high_max;
            has_room_q <= dest_has_room;
        end
        assign dest_good = base_ok_q && has_room_q &&
            !(base_high_max_q && span_end_q[32] && span_end_q[31:0] != 0);
    end else begin : live_destination
        assign dest_good = dest_base_ok && dest_has_room &&
            !(dest_base_high_max && host_span_end_low[32] && host_span_end_low[31:0] != 0);
    end
    wire live_terminal_owner_match = terminal_slot == copy_slot &&
        terminal_tag == copy_tag && terminal_cookie == copy_cookie;
    logic terminal_owner_match;
    assign terminal_good = terminal_status == 0 && terminal_owner_match;
    assign ack_matches = host_ack_slot == copy_slot && host_ack_tag == copy_tag &&
        host_ack_cookie == copy_cookie;

    wire advance_owner;
    wire fence_open;
    wire take_release = release_valid && release_ready;
    if (STAGED_RELEASE_COUNT) begin : staged_release_count
        logic accepted_release;
        always_ff @(posedge clk or negedge reset_n)
            if (!reset_n) accepted_release <= 0;
            else accepted_release <= take_release;

        // The owner retires on the normal release edge. The next fence
        // waits for the private sequence update before it can be checked.
        assign advance_owner = accepted_release;
        assign fence_open = !accepted_release;
    end else begin : immediate_release_count
        assign advance_owner = take_release;
        assign fence_open = 1'b1;
    end
    wire empty_has_fence = interlock_ok && fence_open && fence_valid;
    assign present_dest = reset_n && interlock_ok && state == DESTINATION &&
        host_dest_valid && owner_matches;
    // A terminal outside COPYING must block every other handshake on that
    // edge. Its owner fields matter only when COPYING can accept it.
    wire session_violation = abort || (interlock_armed && !interlock_ok) || epoch_changed ||
                             (terminal_valid && state != COPYING);
    if (STAGED_TERMINAL_OWNER) begin : staged_terminal_owner
        (* preserve, dont_retime *) logic owner_match_q;
        // The board's native copy snapshots this owner before CHECK and
        // holds it through OFFER, ACTIVE and terminal retirement. Credits
        // hold their own owner throughout COPYING.
        always_ff @(posedge clk or negedge reset_n) begin
            if (!reset_n)
                owner_match_q <= 0;
            else
                owner_match_q <= state == COPYING && !abort && interlock_ok &&
                                 !epoch_changed && live_terminal_owner_match;
        end
        assign terminal_owner_match = owner_match_q;
`ifndef SYNTHESIS
        always @(posedge clk)
            if (reset_n && state == COPYING && terminal_valid && !session_violation)
                assert (owner_match_q == live_terminal_owner_match);
`endif
    end else begin : live_terminal_owner
        assign terminal_owner_match = live_terminal_owner_match;
    end
    assign allow = reset_n && interlock_ok && !session_violation;
    assign fence_ready = allow && state == EMPTY && fence_open && (!fence_valid || fence_good);
    assign host_dest_ready = allow && state == DESTINATION && owner_matches && copy_drained &&
                             (!host_dest_valid || dest_good);
    assign copy_valid = allow && state == OFFER_COPY && copy_drained;
    assign terminal_ready = allow && state == COPYING && (!terminal_valid || terminal_good);
    assign host_ack_ready = allow && state == WAIT_ACK && ack_armed && copy_drained;
    assign host_ack_accepted = host_ack_valid && host_ack_ready && ack_matches;
    assign release_valid = allow && state == OFFER_RELEASE && copy_drained;
    assign release_slot = copy_slot;
    assign release_tag = copy_tag;
    assign busy = state != EMPTY;
    assign quarantined = state == QUARANTINE;

    wire take_fence = fence_valid && fence_ready;
    wire take_destination = host_dest_valid && host_dest_ready;

    // A payload preloaded in EMPTY or DESTINATION has no owner until
    // its exact handshake succeeds. The state machine controls visibility.
    wire capture_fence = STABLE_BAR_DESTINATION ? state == EMPTY : take_fence;
    wire capture_destination = STABLE_BAR_DESTINATION ? state == DESTINATION : take_destination;
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            next_cookie <= FIRST_COOKIE;
            cookie_available <= FIRST_COOKIE != 0;
            cookie_advance <= 0;
        end else begin
            cookie_advance <= take_fence;
            if (cookie_advance) begin
                next_cookie <= next_cookie + 32'd1;
                cookie_available <= next_cookie != 32'hffff_ffff;
            end
        end
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            expected_slot <= 0;
            expected_sequence <= 0;
            locked_epochs <= 0;
            saved_persona <= 0;
            saved_stream <= 0;
            copy_slot <= 0;
            copy_tag <= '0;
            copy_source <= 0;
            copy_host_base <= 0;
            copy_length <= 0;
            copy_host_span <= 0;
            copy_cookie <= 0;
            copy_marker_lines <= 0;
        end else begin
            if (take_fence) begin
                locked_epochs <= 1;
                saved_persona <= persona_epoch;
                saved_stream <= stream_epoch;
            end
            if (capture_fence) begin
                copy_slot <= fence_slot;
                copy_tag <= fence_tag;
                copy_source <= fence_address;
                copy_length <= fence_length;
                copy_marker_lines <= {1'b0, fence_length[31:5]} + 28'(|fence_length[4:0]);
                copy_cookie <= next_cookie;
            end
            if (capture_destination) begin
                copy_host_base <= host_dest_base;
                copy_host_span <= host_dest_span;
            end
            if (advance_owner) begin
                expected_slot <= expected_slot == 5 ? 3'd0 : expected_slot + 3'd1;
                expected_sequence <= expected_sequence + 32'd1;
            end
        end
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= EMPTY;
            interlock_armed <= 0;
            ack_armed <= 0;
        end else begin
            if (interlock_ok) interlock_armed <= 1;
            // A held early or wrong ACK cannot become a new request after drain.
            ack_armed <= !host_ack_valid;
            if (session_violation) begin
                state <= QUARANTINE;
            end else begin
                case (state)
                    // This case is already out of reset and has passed
                    // the live session veto. Keep those checks on all ports.
                    EMPTY: if (empty_has_fence && !fence_good) state <= QUARANTINE;
                           else if (empty_has_fence && fence_good) state <= DESTINATION;
                    DESTINATION: if (present_dest && !dest_good) state <= QUARANTINE;
                                 else if (take_destination) state <= OFFER_COPY;
                    OFFER_COPY: if (!copy_drained) state <= QUARANTINE;
                                else if (copy_valid && copy_ready) state <= COPYING;
                    COPYING: if (terminal_valid && !terminal_good) state <= QUARANTINE;
                             else if (terminal_valid && terminal_ready) state <= DRAIN;
                    DRAIN: if (copy_drained) state <= WAIT_ACK;
                    WAIT_ACK: if (!copy_drained) state <= QUARANTINE;
                              else if (interlock_ok && host_ack_valid && ack_armed && ack_matches)
                                  state <= OFFER_RELEASE;
                    OFFER_RELEASE: if (!copy_drained) state <= QUARANTINE;
                                   else if (interlock_ok && release_ready) state <= EMPTY;
                    QUARANTINE: begin end
                    default: state <= QUARANTINE;
                endcase
            end
        end
    end
endmodule
