// One bounded HawkEye H2C upload through the native Avalon-ST TLP interface.
// A static slot grant excludes codec, PR and PIO traffic for the entire upload.
module hawkeye_dma_h2c #(
    parameter bit DUAL_SLOT = 0,
    parameter int COMPLETION_TIMEOUT = 4096,
    parameter int RECEIVE_TIMEOUT = COMPLETION_TIMEOUT,
    parameter int STORE_TIMEOUT = 4096,
    parameter bit REGISTER_RID_MATCH = 0,
    parameter bit REGISTER_READ_LENGTHS = 0,
    parameter bit SPECULATE_HEADER_COUNT = 0,
    parameter int SLOT_COUNT = DUAL_SLOT ? 2 : 1,
    parameter int READ_TAGS = 2,  // Supported windows: 2, 4 or 8 requests.
    localparam int SLOT_BITS = SLOT_COUNT == 3 ? 2 : 1
) (
    input logic clk, reset_n, link_up, bus_master, config_valid,
    input logic [15:0] requester_id, requester_id_next,
    input logic cmd_valid, slot_granted,
    output logic cmd_ready, slot_held,
    input logic cmd_bank,
    input logic [SLOT_BITS-1:0] cmd_slot,
    input logic [63:0] cmd_host_base,
    input logic [31:0] cmd_host_span, cmd_length,
    output logic read_valid, read_offer,
    input logic read_issue,
    output logic [255:0] read_tlp,
    input logic rx_valid, rx_sop, rx_eop, rx_error,
    input logic [255:0] rx_tlp,
    output logic mem_bank,
    output hawkeye_mem_pkg::mem_request_t mem_request,
    input hawkeye_mem_pkg::mem_response_t mem_response,
    output logic done_valid, quarantine,
    input logic done_ready,
    output logic [2:0] status
);
    import hawkeye_mem_pkg::*;
    localparam logic [31:0] MAX_PACKET = 32'h003fff80;
    localparam int TAG_BITS = $clog2(READ_TAGS);
    localparam int GROUP_LINES = READ_TAGS * 4;
    localparam int LINE_INDEX_BITS = $clog2(GROUP_LINES);
    localparam int HALF_INDEX_BITS = LINE_INDEX_BITS + 1;
    localparam int GROUP_ADDRESS_BITS = LINE_INDEX_BITS + 5;
    typedef logic [TAG_BITS-1:0] lane_t;
    typedef logic [TAG_BITS:0] issue_count_t;
    typedef logic [LINE_INDEX_BITS:0] line_count_t;
    typedef logic [HALF_INDEX_BITS:0] half_count_t;
    typedef logic [HALF_INDEX_BITS-1:0] half_index_t;
    // Legacy readback uses tag zero. Reserve the top tags of the five-bit space.
    localparam logic [7:0] DMA_TAG = 8'(32 - READ_TAGS);
    // The unchanged Bank A port counts 15 pending pairs. This local cap
    // leaves three counts before the existing four-bit counter fills.
    localparam line_count_t WRITE_CREDITS = line_count_t'(12);
    localparam logic [6:0] WRITE_ID = 7'h7e;
    localparam logic [2:0] OK = 0, BAD_RANGE = 1, OFFLINE = 2,
                           BAD_COMPLETION = 3, TIMEOUT = 4, DDR_ERROR = 5;
    typedef enum logic [2:0] {IDLE, CHECK_DESCRIPTOR, TRANSFER, STORE, COMPLETE, QUARANTINE} state_t;
    state_t state;
    (* preserve, dont_retime *) logic receive_started, receive_drain_pending;
    wire requesting = state == TRANSFER && !receive_started;
    wire receiving = state == TRANSFER && receive_started && !receive_drain_pending;
    logic terminal_pending;
    (* preserve, dont_retime *) logic request_abort_pending;
    (* preserve, dont_retime *) logic tx_window_active;
    logic descriptor_shape_ok, descriptor_online, descriptor_address_ok, descriptor_span_ok;
    logic [31:0] padded_left, tail_strobe;
    // Legal source addresses and request lengths count 32-byte lines.
    logic [58:0] next_source_line;
    logic [3:0] dest_page;
    logic [16:0] dest_beat;
    logic [15:0] request_id;
    // Each request stays within a 128-byte boundary. A single packet owner
    // may use all tags, with any inter-tag order but ordered splits per tag.
    issue_count_t issues;
    lane_t response_lane;
    logic [3:0] lane_halves [READ_TAGS];
    half_count_t received_halves;
    logic [3:0] packet_halves;
    line_count_t write_beats, writes_issued, writes_replied;
    localparam int WRITE_WINDOW_BITS = $clog2(WRITE_CREDITS + 1);
    logic [WRITE_WINDOW_BITS-1:0] outstanding_writes;
    (* preserve, dont_retime *) logic fence_ready;
    logic commit_final, commit_active;
    logic store_valid;
    logic [255:0] store_data;
    logic [31:0] store_strobe;
    logic address_sent, data_sent;
    localparam int MAX_TIMEOUT = COMPLETION_TIMEOUT > STORE_TIMEOUT ? COMPLETION_TIMEOUT : STORE_TIMEOUT;
    localparam int WATCH_BITS = $clog2(MAX_TIMEOUT + 1);
    logic [WATCH_BITS-1:0] request_watchdog, watchdog, commit_watchdog;
    localparam int RECEIVE_WATCH_BITS = $clog2(RECEIVE_TIMEOUT + 1);
    logic [RECEIVE_WATCH_BITS-1:0] receive_watchdog;
    // The transmit admission deadline is unchanged, including a group whose
    // following request has yet to issue. Only a fully issued group may wait
    // through the longer receive window. Count from the first accepted MRd.
    wire receive_timed_out = (more_to_issue || RECEIVE_TIMEOUT == COMPLETION_TIMEOUT) ?
        watchdog == WATCH_BITS'(COMPLETION_TIMEOUT) :
        receive_watchdog == RECEIVE_WATCH_BITS'(RECEIVE_TIMEOUT);
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) receive_watchdog <= 0;
        else if (!receiving) receive_watchdog <= 0;
        else if (!receive_timed_out) receive_watchdog <= receive_watchdog + 1'b1;
    end
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            request_watchdog <= 0;
            watchdog <= 0;
        end else begin
            if (requesting) request_watchdog <= request_watchdog + 1'b1;
            else request_watchdog <= 0;
            if (receiving) watchdog <= watchdog + 1'b1;
            else watchdog <= 0;
        end
    end
    logic receive_bank;
    (* preserve, dont_retime *) logic capture_low, captured_requester_ok, captured_lane_ok;
    (* preserve, dont_retime *) logic capture_completion, late_completion;
    logic capture_high;
    half_index_t captured_index;
    logic [127:0] captured_low, captured_high;

    // Private request_id tracks the live ID on every idle edge.
    always_ff @(posedge clk) begin
        if (state == IDLE) request_id <= requester_id;
    end
    wire [15:0] current_request_next =
        (state == IDLE) ? requester_id : request_id;
    (* preserve, dont_retime *) logic rid_match_q;
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) rid_match_q <= 1;
        else rid_match_q <= requester_id_next == current_request_next;
    end
    wire rid_match = REGISTER_RID_MATCH ? rid_match_q : (requester_id == request_id);
    wire online = link_up && bus_master && config_valid && rid_match;
    wire [32:0] padded_length = ({1'b0, cmd_length} + 33'd31) & ~33'd31;
    // A legal rounded length fits 17 bits in units of 32-byte lines.
    // Detect the carry out of the low address bits and into an all-ones
    // high address, and compare the padded length using whole span lines.
    localparam int LENGTH_LINE_BITS = $clog2((MAX_PACKET >> 5) + 1);
    localparam int LENGTH_ADDRESS_BITS = LENGTH_LINE_BITS + 5;
    wire [LENGTH_LINE_BITS-1:0] command_whole_lines = cmd_length[5+:LENGTH_LINE_BITS];
    wire command_partial_line = |cmd_length[4:0];
    wire [LENGTH_LINE_BITS:0] host_whole_end =
        {1'b0, cmd_host_base[5+:LENGTH_LINE_BITS]} + {1'b0, command_whole_lines};
    wire command_wraps = (&cmd_host_base[63:LENGTH_ADDRESS_BITS]) &&
        (host_whole_end[LENGTH_LINE_BITS] || (command_partial_line && (&host_whole_end[LENGTH_LINE_BITS-1:0])));
    wire [LENGTH_LINE_BITS-1:0] span_whole_lines = cmd_host_span[5+:LENGTH_LINE_BITS];
    wire span_fits = (|cmd_host_span[31:LENGTH_ADDRESS_BITS]) || span_whole_lines > command_whole_lines ||
        (span_whole_lines == command_whole_lines && !command_partial_line);
    wire [63:0] request_address = {next_source_line, 5'd0};
    wire command_range_ok = descriptor_shape_ok && descriptor_address_ok && descriptor_span_ok;
    // Nonfinal groups end at a group boundary, so the next group's full
    // 128-byte lengths can be planned while returns for this group arrive.
    wire [26:0] source_lines_left = padded_left[31:5];
    wire line_count_t boundary_lines = line_count_t'(GROUP_LINES) -
                                      line_count_t'(next_source_line[LINE_INDEX_BITS-1:0]);
    wire line_count_t initial_total = source_lines_left < 27'(boundary_lines) ?
                                     line_count_t'(source_lines_left) : boundary_lines;
    wire [2:0] first_room = 3'd4 - {1'b0, next_source_line[1:0]};
    line_count_t planned_total;
    logic planned_final;
    wire prepare_following = state == STORE && !commit_active && !planned_final;
    wire prepare_group = state == CHECK_DESCRIPTOR || prepare_following;
    logic [2:0] planned_lines [READ_TAGS];
    logic [2:0] next_planned_lines [READ_TAGS];
    half_index_t planned_start [READ_TAGS];
    function automatic logic [2:0] length_for_lane(
        input line_count_t total, input logic [2:0] first, input int lane
    );
        line_count_t start_line;
        if (lane == 0)
            return total < line_count_t'(first) ? 3'(total) : first;
        start_line = line_count_t'(first) + line_count_t'(4 * (lane - 1));
        if (total <= start_line)
            return 0;
        return total - start_line >= line_count_t'(4) ? 3'd4 : 3'(total - start_line);
    endfunction

    if (REGISTER_READ_LENGTHS) begin : registered_lengths
        // Stage the first-group geometry on the existing descriptor capture
        // edge. Only the first group may start inside a 128-byte request.
        logic [2:0] first_room_q;
        line_count_t initial_total_q;
        wire line_count_t cmd_boundary = line_count_t'(GROUP_LINES) -
            line_count_t'(cmd_host_base[5+:LINE_INDEX_BITS]);
        wire line_count_t cmd_low_lines = line_count_t'(cmd_length[5+:LINE_INDEX_BITS]) +
            line_count_t'(|cmd_length[4:0]);
        wire cmd_fills_group = |cmd_length[31:GROUP_ADDRESS_BITS] || cmd_low_lines >= cmd_boundary;
        logic [26:0] remaining_after_group;
        wire line_count_t next_total = remaining_after_group >= 27'(GROUP_LINES) ?
                                       line_count_t'(GROUP_LINES) : line_count_t'(remaining_after_group);
        always_ff @(posedge clk) begin
            if (state == IDLE) begin
                initial_total_q <= cmd_fills_group ? cmd_boundary : cmd_low_lines;
                first_room_q <= 3'd4 - {1'b0, cmd_host_base[6:5]};
            end
            if (state == CHECK_DESCRIPTOR) begin
                planned_total <= initial_total_q;
                planned_final <= source_lines_left == 27'(initial_total_q);
            end
            if (receiving)
                remaining_after_group <= source_lines_left - 27'(planned_total);
            if (prepare_following) begin
                planned_total <= next_total;
                planned_final <= remaining_after_group <= 27'(GROUP_LINES);
            end
        end
        for (genvar index = 0; index < READ_TAGS; index++) begin : lane_plan
            assign next_planned_lines[index] = state == CHECK_DESCRIPTOR ?
                length_for_lane(initial_total_q, first_room_q, index) : length_for_lane(next_total, 3'd4, index);
            always_ff @(posedge clk) begin
                if (prepare_group) planned_lines[index] <= next_planned_lines[index];
                if (state == CHECK_DESCRIPTOR) begin
                    planned_start[index] <= index == 0 ? 0 : half_index_t'(2*first_room_q + 8*(index-1));
                end
                if (prepare_following) begin
                    planned_start[index] <= half_index_t'(8*index);
                end
            end
        end
    end else begin : direct_lengths
        assign planned_total = initial_total;
        assign planned_final = source_lines_left == 27'(initial_total);
        for (genvar index = 0; index < READ_TAGS; index++) begin : lane_plan
            assign planned_lines[index] = length_for_lane(initial_total, first_room, index);
            assign next_planned_lines[index] = 0;
            assign planned_start[index] = index == 0 ? 0 : half_index_t'(2*first_room + 8*(index-1));
        end
    end

    lane_t send_lane;
    logic [63:0] issued_address;
    logic next_tx_available;
    logic more_to_issue;
    logic [2:0] request_lines;
    if (REGISTER_READ_LENGTHS) begin : offered_length
        logic [2:0] offered_lines;
        lane_t send_tag_offset;
        logic [LINE_INDEX_BITS-1:0] send_line;
        wire lane_t next_tag_offset = send_tag_offset + 1'b1;
        wire [2:0] following_lines = next_tag_offset == 0 ? 3'd0 : planned_lines[next_tag_offset];
        // The static plan is private until REQUEST issues. Only the
        // currently offered request advances on native TX acceptance.
        always_ff @(posedge clk) begin
            if (prepare_group) begin
                offered_lines <= next_planned_lines[0];
                send_tag_offset <= 0;
                send_line <= state == CHECK_DESCRIPTOR ? next_source_line[LINE_INDEX_BITS-1:0] : '0;
            end else if (read_issue) begin
                offered_lines <= following_lines;
                send_tag_offset <= next_tag_offset;
                send_line <= {lane_t'(send_line[LINE_INDEX_BITS-1:2] + 1'b1), 2'd0};
            end
        end
        assign more_to_issue = offered_lines != 0;
        assign request_lines = offered_lines;
        assign send_lane = send_tag_offset;
        assign issued_address = {request_address[63:GROUP_ADDRESS_BITS], send_line, 5'd0};
        assign next_tx_available = following_lines != 0;
        assign read_offer = tx_window_active;
    end else begin : direct_offer
        wire lane_t address_block = request_address[GROUP_ADDRESS_BITS-1:7] + send_lane;
        assign send_lane = requesting ? '0 : lane_t'(issues);
        assign issued_address = requesting ? request_address :
            {request_address[63:GROUP_ADDRESS_BITS], address_block, 7'd0};
        assign request_lines = planned_lines[send_lane];
        assign more_to_issue = issues < issue_count_t'(READ_TAGS) && request_lines != 0;
        assign next_tx_available = 0;
        assign read_offer = (requesting || send_following) && !request_abort_pending;
    end
    wire send_following = receiving && more_to_issue;
    wire [9:0] request_dwords = {4'd0, request_lines, 3'd0};
    wire [7:0] send_tag = DMA_TAG | 8'(send_lane);
    wire [7:0] completion_type = rx_tlp[31:24];
    wire [9:0] completion_dwords = rx_tlp[9:0];
    wire [4:0] completion_halves = completion_dwords[6:2];
    wire half_count_t group_halves = half_count_t'(planned_total) << 1;
    wire lane_t lane = packet_halves != 0 ? response_lane : lane_t'(rx_tlp[79:72]);
    wire completion_sop = rx_valid && rx_sop && (completion_type == 8'h4a || completion_type == 8'h0a);
    wire rx_completion = (rx_valid && packet_halves != 0) || completion_sop;
    // MRds in this reserved tag namespace can only complete while a group
    // is receiving. A late header takes the same registered rejection cut.
    wire outside_group = completion_sop && !receiving &&
                         (rx_tlp[79:72] & (8'hff << TAG_BITS)) == DMA_TAG;
    wire rx_requester_ok = rx_tlp[95:80] == request_id;
    wire rx_header_shape_ok = rx_sop && !rx_eop && !rx_error && completion_type == 8'h4a &&
        !rx_tlp[14] && rx_tlp[47:44] == 0 && rx_tlp[67:64] == 0 &&
        completion_dwords[9:7] == 0 && completion_dwords[2:0] == 0 && completion_dwords != 0;
    wire [READ_TAGS-1:0] rx_lane_matches;
    for (genvar index = 0; index < READ_TAGS; index++) begin : header_lane
        wire [3:0] extent = {planned_lines[index], 1'b0};
        wire [3:0] remaining = extent - lane_halves[index];
        wire [2:0] expected_index =
            (index == 0 ? {next_source_line[1:0], 1'b0} : 3'd0) + lane_halves[index][2:0];
        // Validate each lane's accounting in parallel with the tag decode.
        assign rx_lane_matches[index] = rx_tlp[79:72] == (DMA_TAG | 8'(index)) &&
            issues > issue_count_t'(index) && extent > lane_halves[index] &&
            rx_tlp[43:32] == {4'd0, remaining, 4'd0} && rx_tlp[70:68] == expected_index &&
            completion_halves <= {1'b0, remaining};
    end
    wire rx_lane_ok = |rx_lane_matches;
    wire [4:0] continuation = packet_halves == 1 ? 5'd1 : 5'd2;
    wire half_count_t new_halves = received_halves + half_count_t'(continuation);
    wire captured_low_valid = capture_low && captured_requester_ok && captured_lane_ok;
    wire rejected_completion = capture_completion && !captured_low_valid;
    wire receive_now = online && !rejected_completion && !late_completion && !receive_timed_out;
    wire count_header = receiving && rx_completion && packet_halves == 0;
    wire count_body = receiving && rx_completion && packet_halves != 0 && !rx_sop && !rx_error &&
                      rx_eop == (packet_halves <= 2);
    wire receive_header_shape = receive_now && count_header && rx_header_shape_ok;
    wire counted_header = count_header && (SPECULATE_HEADER_COUNT ||
                          (rx_header_shape_ok && rx_requester_ok && rx_lane_ok));
    wire receive_body = receive_now && count_body;
    // The receive drain commits the final registered beat before ownership moves.
    // A successful handoff switches receive banks. The opposite bank belongs
    // exclusively to commit until its final B fence retires.
    wire prepare_commit = state == STORE && !commit_active;
    wire handoff = prepare_commit && online && !late_completion;
    wire store_register_free = commit_active && !store_valid;
    wire prepare_store = store_register_free && writes_issued < write_beats &&
                         outstanding_writes < WRITE_WINDOW_BITS'(WRITE_CREDITS) && state != QUARANTINE;
    wire writing = commit_active && store_valid;
    wire accepted_address = address_sent || (mem_request.awvalid && mem_response.awready);
    wire accepted_data = data_sent || (mem_request.wvalid && mem_response.wready);
    wire accepted_write = writing && accepted_address && accepted_data;
    wire retired_write = mem_request.bready && mem_response.bvalid;
    wire response_error = mem_response.bresp != 0;
    wire bad_b = retired_write && (response_error || mem_response.bid != WRITE_ID);
    wire commit_timeout = commit_active && commit_watchdog == WATCH_BITS'(STORE_TIMEOUT);
    wire commit_done = retired_write && writes_replied + 1'b1 == write_beats;

    // Keep the first issue and the last accepted body on independent local
    // flops. The latter reserves the same drain cycle as the old state.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            receive_started <= 0;
            receive_drain_pending <= 0;
        end else begin
            if (prepare_group) receive_started <= 0;
            else if (requesting && read_issue) receive_started <= 1;
            receive_drain_pending <= receive_body && new_halves == group_halves &&
                                     !(commit_active && (bad_b || commit_timeout));
        end
    end

    // Speculatively maintain private counters. A bad completion, a failed
    // fence, or loss of ownership still prevents every publication above.
    // Group counters reload during planning, independently of TX ready.
    always_ff @(posedge clk) begin
        if (prepare_group) begin
            issues <= 0;
            received_halves <= 0;
            for (int index = 0; index < READ_TAGS; index++)
                lane_halves[index] <= 0;
        end else begin
            if (read_issue) issues <= issues + 1'b1;
            if (counted_header) begin
                received_halves <= received_halves + 1'b1;
                response_lane <= lane;
                lane_halves[lane] <= lane_halves[lane] + 4'd1;
            end
            if (count_body) begin
                lane_halves[lane] <= lane_halves[lane] + continuation[3:0];
                received_halves <= new_halves;
            end
        end
    end

    assign cmd_ready = reset_n && state == IDLE && slot_granted && !late_completion;
    assign slot_held = state != IDLE;
    wire request_abort = !online || (requesting ? request_watchdog : watchdog) == WATCH_BITS'(COMPLETION_TIMEOUT);
    assign read_valid = read_offer && !request_abort && !rejected_completion && !late_completion && !bad_b && !commit_timeout;

    // Qualify terminal publication and stop the offer at the original
    // edge. Carry that local result separately into next-state decode.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) request_abort_pending <= 0;
        else request_abort_pending <= read_offer && request_abort;
    end
    assign read_tlp = {128'd0, issued_address[31:0], issued_address[63:32],
                       request_id, send_tag, 8'hff, 8'h20, 14'd0, request_dwords};
    assign done_valid = terminal_pending;
    assign quarantine = state == QUARANTINE || late_completion;

    always_comb begin
        mem_request = '0;
        mem_request.awvalid = writing && !address_sent;
        mem_request.awaddr = {33'd0, mem_bank, 4'd0, dest_page, dest_beat, 5'd0};
        mem_request.awid = WRITE_ID;
        mem_request.wvalid = writing && !data_sent;
        mem_request.wdata = store_data;
        mem_request.bready = fence_ready;
        mem_request.wstrb = store_strobe;
    end

    // Each completed AW/W pair opens one response credit. B-ready is the
    // registered nonempty flag, updated on the same edges as the counters.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            outstanding_writes <= 0;
            fence_ready <= 0;
        end else if (prepare_commit) begin
            outstanding_writes <= 0;
            fence_ready <= 0;
        end else case ({accepted_write, retired_write})
            2'b10: begin
                outstanding_writes <= outstanding_writes + 1'b1;
                fence_ready <= 1;
            end
            2'b01: begin
                outstanding_writes <= outstanding_writes - 1'b1;
                fence_ready <= outstanding_writes != 1;
            end
            default: begin end
        endcase
    end

    // Commit accepted payload at the existing edge. A sampled malformed
    // completion blocks its successor before the terminal state changes.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            capture_low <= 0;
            captured_requester_ok <= 0;
            captured_lane_ok <= 0;
            capture_completion <= 0;
            capture_high <= 0;
            late_completion <= 0;
        end else begin
            capture_low <= receive_header_shape || receive_body;
            captured_requester_ok <= !rx_sop || rx_requester_ok;
            captured_lane_ok <= !rx_sop || rx_lane_ok;
            capture_completion <= receiving && receive_now && rx_completion;
            capture_high <= receive_body && continuation == 2;
            late_completion <= outside_group;
        end
    end

    always_ff @(posedge clk) begin
        captured_index <= planned_start[lane] + half_index_t'(lane_halves[lane]);
        // Only validated capture publishes this data. An accepted header always
        // has SOP and an accepted continuation never has SOP.
        captured_low <= rx_sop ? rx_tlp[255:128] : rx_tlp[127:0];
        captured_high <= rx_tlp[255:128];
    end

    // Each legal completion has at most eight halves. The remaining count
    // fits four bits after consuming the header. A header can start the
    // count before full validation since the registered reject blocks its
    // successor and quarantines the upload before issuing DDR writes.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) packet_halves <= 0;
        else if (requesting) packet_halves <= 0;
        else if (!rejected_completion && count_header) packet_halves <= completion_halves[3:0] - 4'd1;
        else if (!rejected_completion && count_body) packet_halves <= packet_halves - continuation[3:0];
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) receive_bank <= 0;
        else if (handoff) receive_bank <= !receive_bank;
    end

    // Adjacent halves always use opposite parity memories, including an
    // odd-to-even continuation crossing a 32-byte line boundary. Only the
    // receive bank is written and only the commit bank is read. The SDP
    // synchronous read is the existing store-data register edge.
    wire captured_odd = captured_index[0];
    wire [LINE_INDEX_BITS-1:0] captured_line = captured_index[HALF_INDEX_BITS-1:1];
    wire [LINE_INDEX_BITS-1:0] next_line = captured_line + 1'b1;
    wire [LINE_INDEX_BITS:0] even_address = {receive_bank, (captured_odd ? next_line : captured_line)};
    wire [LINE_INDEX_BITS:0] odd_address = {receive_bank, captured_line};
    wire [LINE_INDEX_BITS:0] read_address = {!receive_bank, writes_issued[LINE_INDEX_BITS-1:0]};
    wire write_even = captured_odd ? capture_high : captured_low_valid;
    wire write_odd = captured_odd ? captured_low_valid : capture_high;
    wire [127:0] even_data = captured_odd ? captured_high : captured_low;
    wire [127:0] odd_data = captured_odd ? captured_low : captured_high;
    for (genvar word = 0; word < 4; word++) begin : payload_words
        (* ramstyle = "M20K, no_rw_check" *) logic [31:0] even_ram [0:2*GROUP_LINES-1];
        (* ramstyle = "M20K, no_rw_check" *) logic [31:0] odd_ram [0:2*GROUP_LINES-1];
        logic [31:0] read_even, read_odd;

        always_ff @(posedge clk) begin
            if (write_even)
                even_ram[even_address] <= even_data[word*32+:32];
            if (write_odd)
                odd_ram[odd_address] <= odd_data[word*32+:32];
            if (store_register_free) begin
                read_even <= even_ram[read_address];
                read_odd <= odd_ram[read_address];
            end
        end
        assign store_data[word*32+:32] = read_even;
        assign store_data[128+word*32+:32] = read_odd;
    end

    always_ff @(posedge clk) begin
        if (store_register_free)
            store_strobe <= commit_final && writes_issued + 1'b1 == write_beats ? tail_strobe : '1;
    end

    // These datapath registers are owned only after CHECK_DESCRIPTOR and
    // are loaded in IDLE before every command. Keep the global reset and
    // terminal fault decode on the publication controls.
    always_ff @(posedge clk) begin
        if (state == IDLE) begin
            mem_bank <= cmd_bank;
            next_source_line <= cmd_host_base[63:5];
            // The third aperture skips both legacy NV12 scratch surfaces.
            dest_page <= SLOT_COUNT == 3 && cmd_slot == SLOT_BITS'(2) ? 4'd8 : {3'd0, cmd_slot[0]};
            dest_beat <= 0;
            padded_left <= padded_length[31:0];
            descriptor_address_ok <= !command_wraps;
            descriptor_span_ok <= span_fits;
            descriptor_shape_ok <= int'(cmd_slot) < SLOT_COUNT && cmd_host_base != 0 &&
                                   cmd_host_base[4:0] == 0 && cmd_length != 0 && cmd_length <= MAX_PACKET;
            descriptor_online <= link_up && bus_master && config_valid;
            for (int byte_lane = 0; byte_lane < 32; byte_lane++)
                tail_strobe[byte_lane] <= cmd_length[4:0] == 0 || 5'(byte_lane) < cmd_length[4:0];
        end else begin
            if (state == STORE && !commit_active && !planned_final) begin
                next_source_line <= next_source_line + 59'(planned_total);
                padded_left <= padded_left - (32'(planned_total) << 5);
            end
            if (accepted_write)
                dest_beat <= dest_beat + 1'b1;
        end
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= IDLE;
            tx_window_active <= 0;
            terminal_pending <= 0;
            status <= OK;
            write_beats <= 0;
            writes_issued <= 0;
            writes_replied <= 0;
            store_valid <= 0;
            address_sent <= 0;
            data_sent <= 0;
            commit_active <= 0;
            commit_final <= 0;
            commit_watchdog <= 0;
        end else begin
            if (terminal_pending && done_ready)
                terminal_pending <= 0;
            if (prepare_commit) begin
                commit_active <= handoff;
                commit_final <= planned_final;
                commit_watchdog <= 0;
                write_beats <= planned_total;
                writes_issued <= 0;
                writes_replied <= 0;
                store_valid <= 0;
                address_sent <= 0;
                data_sent <= 0;
            end else if (commit_active) begin
                if (!commit_timeout)
                    commit_watchdog <= commit_watchdog + 1'b1;
                address_sent <= accepted_address;
                data_sent <= accepted_data;
                if (prepare_store && !bad_b && !commit_timeout && online && !rejected_completion && !late_completion &&
                    !(receiving && receive_timed_out))
                    store_valid <= 1;
                if (accepted_write) begin
                    store_valid <= 0;
                    writes_issued <= writes_issued + 1'b1;
                    address_sent <= 0;
                    data_sent <= 0;
                end
                if (retired_write)
                    writes_replied <= writes_replied + 1'b1;
                if (commit_done)
                    commit_active <= 0;
            end
            // Retain the lease on any ambiguous outcome, including a fault
            // with the following PCIe read already handed to the HIP. A
            // presented AW/W pair may finish but nothing may be reused.
            if (state != QUARANTINE && late_completion) begin
                status <= BAD_COMPLETION;
                terminal_pending <= state != IDLE;
                tx_window_active <= 0;
                state <= QUARANTINE;
            end else if (state != QUARANTINE && commit_active &&
                         (bad_b || commit_timeout || !online || (requesting && request_abort))) begin
                status <= bad_b ? DDR_ERROR : (!online ? OFFLINE : TIMEOUT);
                terminal_pending <= 1;
                tx_window_active <= 0;
                state <= QUARANTINE;
            end else case (state)
                IDLE: begin
                    if (cmd_valid && cmd_ready) begin
                        status <= OK;
                        state <= CHECK_DESCRIPTOR;
                    end
                end
                CHECK_DESCRIPTOR: begin
                    if (!command_range_ok || !descriptor_online || !online) begin
                        status <= command_range_ok ? OFFLINE : BAD_RANGE;
                        terminal_pending <= 1;
                        state <= COMPLETE;
                    end else begin
                        // Admission and arbitration observe the same edge.
                        tx_window_active <= 1;
                        state <= TRANSFER;
                    end
                end
                TRANSFER: begin
                    if (receive_drain_pending) begin
                        state <= STORE;
                    end else if (requesting) begin
                        if (request_abort_pending) begin
                            tx_window_active <= 0;
                            if (done_ready) state <= IDLE;
                            else state <= COMPLETE;
                        end else if (request_abort) begin
                            status <= online ? TIMEOUT : OFFLINE;
                            terminal_pending <= 1;
                            tx_window_active <= 0;
                        end else if (read_issue) begin
                            tx_window_active <= next_tx_available;
                        end
                    end else begin
                        if (read_issue && send_following)
                            tx_window_active <= next_tx_available;
                        if (rejected_completion || !online || receive_timed_out) begin
                            status <= rejected_completion ? BAD_COMPLETION : (online ? TIMEOUT : OFFLINE);
                            terminal_pending <= 1;
                            tx_window_active <= 0;
                            state <= QUARANTINE;
                        end
                    end
                end
                STORE: if (!online) begin
                    status <= OFFLINE;
                    terminal_pending <= 1;
                    state <= QUARANTINE;
                end else if (!commit_active) begin
                    // This edge changes ownership of the completed receive bank.
                    if (planned_final) begin
                        state <= COMPLETE;
                    end else begin
                        tx_window_active <= 1;
                        state <= TRANSFER;
                    end
                end
                COMPLETE: if (commit_active) begin
                    if (commit_done && commit_final) begin
                        status <= OK;
                        terminal_pending <= 1;
                    end
                end else if (terminal_pending && done_ready) state <= IDLE;
                // An uncertain PCIe completion makes this tag unsafe to reuse.
                QUARANTINE: begin end
                default: begin
                    tx_window_active <= 0;
                    state <= QUARANTINE;
                end
            endcase
        end
    end
endmodule

// Trial 39 candidate. A descriptor owns this engine until its last B fence.
// Each receive window borrows one of four in-order payload banks. Tags may
// recycle after the whole group arrives, payload banks only after DDR retire.
module hawkeye_dma_h2c_overlap39 #(
    parameter bit DUAL_SLOT = 0,
    parameter int COMPLETION_TIMEOUT = 4096,
    parameter int RECEIVE_TIMEOUT = COMPLETION_TIMEOUT,
    parameter int STORE_TIMEOUT = 4096,
    parameter bit REGISTER_RID_MATCH = 0,
    parameter bit REGISTER_READ_LENGTHS = 0,
    parameter bit SPECULATE_HEADER_COUNT = 0,
    parameter int SLOT_COUNT = DUAL_SLOT ? 2 : 1,
    parameter int READ_TAGS = 8,  // Total reserved tags, 8 or 16.
    localparam int SLOT_BITS = SLOT_COUNT == 3 ? 2 : 1
) (
    input logic clk, reset_n, link_up, bus_master, config_valid,
    input logic [15:0] requester_id, requester_id_next,
    input logic cmd_valid, slot_granted,
    output logic cmd_ready, slot_held,
    input logic cmd_bank,
    input logic [SLOT_BITS-1:0] cmd_slot,
    input logic [63:0] cmd_host_base,
    input logic [31:0] cmd_host_span, cmd_length,
    output logic read_valid, read_offer,
    input logic read_issue,
    output logic [255:0] read_tlp,
    input logic rx_valid, rx_sop, rx_eop, rx_error,
    input logic [255:0] rx_tlp,
    output logic mem_bank,
    output hawkeye_mem_pkg::mem_request_t mem_request,
    input hawkeye_mem_pkg::mem_response_t mem_response,
    output logic done_valid, quarantine,
    input logic done_ready,
    output logic [2:0] status
);
    import hawkeye_mem_pkg::*;
    localparam logic [31:0] MAX_PACKET = 32'h003fff80;

    localparam int TAG_BITS = $clog2(READ_TAGS);
    localparam int N = READ_TAGS / 2;
    localparam int GROUP_LINES = N * 4;
    localparam int L = $clog2(GROUP_LINES);
    typedef logic [TAG_BITS-1:0] lane_t;
    typedef logic [L:0] line_count_t;
    typedef logic [L+1:0] half_count_t;
    typedef logic [L:0] half_index_t;
    typedef logic [1:0] bank_t;
    localparam logic [7:0] DMA_TAG = 8'(32 - READ_TAGS);
    localparam int WATCH_BITS = $clog2(STORE_TIMEOUT + 1);
    localparam int RX_BITS = $clog2(RECEIVE_TIMEOUT + 1);
    localparam int TX_BITS = $clog2(COMPLETION_TIMEOUT + 1);
    localparam int WRITE_WINDOW_BITS = 4;
    localparam int WRITE_CREDITS = 12;
    localparam logic [6:0] WRITE_ID = 7'h7e;
    localparam logic [2:0] OK=0, BAD_RANGE=1, OFFLINE=2, BAD_COMPLETION=3, TIMEOUT=4, DDR_ERROR=5;
    typedef enum logic [2:0] {IDLE, CHECK_DESCRIPTOR, TRANSFER, COMPLETE, QUARANTINE} state_t;
    state_t state;
    logic [31:0] tail_strobe;
    logic [3:0] dest_page;
    logic [16:0] dest_beat;
    logic [15:0] request_id;
    logic descriptor_shape_ok, descriptor_online, descriptor_address_ok, descriptor_span_ok;
    logic terminal_pending, issued_any;
    // Private request_id tracks the live ID on every idle edge.
    always_ff @(posedge clk) begin
        if (state == IDLE) request_id <= requester_id;
    end
    wire [15:0] current_request_next =
        (state == IDLE) ? requester_id : request_id;
    (* preserve, dont_retime *) logic rid_match_q;
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) rid_match_q <= 1;
        else rid_match_q <= requester_id_next == current_request_next;
    end
    wire rid_match = REGISTER_RID_MATCH ? rid_match_q : (requester_id == request_id);
    wire online = link_up && bus_master && config_valid && rid_match;
    wire [32:0] padded_length = ({1'b0, cmd_length} + 33'd31) & ~33'd31;
    // A legal rounded length fits 17 bits in units of 32-byte lines.
    // Detect the carry out of the low address bits and into an all-ones
    // high address, and compare the padded length using whole span lines.
    localparam int LENGTH_LINE_BITS = $clog2((MAX_PACKET >> 5) + 1);
    localparam int LENGTH_ADDRESS_BITS = LENGTH_LINE_BITS + 5;
    wire [LENGTH_LINE_BITS-1:0] command_whole_lines = cmd_length[5+:LENGTH_LINE_BITS];
    wire command_partial_line = |cmd_length[4:0];
    wire [LENGTH_LINE_BITS:0] host_whole_end =
        {1'b0, cmd_host_base[5+:LENGTH_LINE_BITS]} + {1'b0, command_whole_lines};
    wire command_wraps = (&cmd_host_base[63:LENGTH_ADDRESS_BITS]) &&
        (host_whole_end[LENGTH_LINE_BITS] || (command_partial_line && (&host_whole_end[LENGTH_LINE_BITS-1:0])));
    wire [LENGTH_LINE_BITS-1:0] span_whole_lines = cmd_host_span[5+:LENGTH_LINE_BITS];
    wire span_fits = (|cmd_host_span[31:LENGTH_ADDRESS_BITS]) || span_whole_lines > command_whole_lines ||
        (span_whole_lines == command_whole_lines && !command_partial_line);

    // The group index modulo two selects its tag set. Modulo four selects
    // its storage. Never let a new plan overwrite live data or tag state.
    bank_t head, tail;
    logic [3:0] occupied, ready_bank, final_bank;
    line_count_t bank_lines [4];
    logic [1:0] live, started, first_reply;
    bank_t window_bank [2];
    half_count_t group_left [2];
    logic [RX_BITS-1:0] rx_timer [2];
    logic [TX_BITS-1:0] tx_timer;
    logic [26:0] source_left;
    logic [58:0] source_line;
    logic tx_active;
    lane_t tx_lane;
    line_count_t tx_left, sent_lines;
    wire tx_owner = tx_lane[TAG_BITS-1];
    wire line_count_t boundary = line_count_t'(GROUP_LINES) - line_count_t'(source_line[L-1:0]);
    wire line_count_t next_total = source_left < 27'(boundary) ? line_count_t'(source_left) : boundary;
    wire [2:0] room = 3'd4 - {1'b0,source_line[1:0]};
    wire [2:0] request_lines = tx_left < line_count_t'(room) ? 3'(tx_left) : room;
    wire [63:0] issued_address = {source_line,5'd0};
    wire [9:0] request_dwords = {4'd0,request_lines,3'd0};
    wire [7:0] send_tag = DMA_TAG | 8'(tx_lane);
    wire allocate = state == TRANSFER && !tx_active && source_left != 0 &&
        !occupied[tail] && !live[tail[0]] && (!live[!tail[0]] || first_reply[!tail[0]]);
    assign read_tlp = {128'd0, issued_address[31:0], issued_address[63:32],
                       request_id, send_tag, 8'hff, 8'h20, 14'd0, request_dwords};

    // Each timer starts with its own first accepted request. Neither an
    // adjacent group's progress nor a partial response resets its deadline.
    wire [1:0] expired;
    for (genvar id=0; id<2; id++) begin : timer
        wire sending = tx_active && tx_owner == 1'(id);
        assign expired[id] = live[id] && started[id] &&
            (sending ? rx_timer[id] == RX_BITS'(COMPLETION_TIMEOUT) :
                       rx_timer[id] == RX_BITS'(RECEIVE_TIMEOUT));
        always_ff @(posedge clk or negedge reset_n)
            if (!reset_n) rx_timer[id] <= 0;
            else if (!live[id] || !started[id]) rx_timer[id] <= 0;
            else if (!expired[id]) rx_timer[id] <= rx_timer[id] + 1'b1;
    end
    wire tx_timeout = tx_active && !started[tx_owner] && tx_timer == TX_BITS'(COMPLETION_TIMEOUT);
    wire timeout_fault = tx_timeout || |expired;
    always_ff @(posedge clk or negedge reset_n)
        if (!reset_n) tx_timer <= 0;
        else if (!tx_active || started[tx_owner]) tx_timer <= 0;
        else if (!tx_timeout) tx_timer <= tx_timer + 1'b1;

    // Latch length, address and RAM offset only at actual TX issue. A lane
    // cannot receive until this edge. Within each tag, splits are ordered.
    logic [READ_TAGS-1:0] lane_live;
    logic [3:0] extent [READ_TAGS], lane_halves [READ_TAGS];
    logic [2:0] start_low [READ_TAGS];
    half_index_t planned_start [READ_TAGS];
    logic [3:0] packet_halves;
    lane_t response_lane;
    wire [7:0] completion_type = rx_tlp[31:24];
    wire [9:0] completion_dwords = rx_tlp[9:0];
    wire [4:0] completion_halves = completion_dwords[6:2];
    wire lane_t lane = packet_halves != 0 ? response_lane : lane_t'(rx_tlp[79:72]);
    wire rx_owner = lane[TAG_BITS-1];
    wire bank_t rx_bank = window_bank[rx_owner];
    wire completion_sop = rx_valid && rx_sop && (completion_type == 8'h4a || completion_type == 8'h0a);
    wire our_tag = (rx_tlp[79:72] & (8'hff << TAG_BITS)) == DMA_TAG;
    wire header = packet_halves == 0 && completion_sop && (our_tag || |live);
    wire body = packet_halves != 0 && rx_valid;
    wire rx_requester_ok = rx_tlp[95:80] == request_id;
    wire rx_header_shape_ok = rx_sop && !rx_eop && !rx_error && completion_type == 8'h4a &&
        !rx_tlp[14] && rx_tlp[47:44] == 0 && rx_tlp[67:64] == 0 &&
        completion_dwords[9:7] == 0 && completion_dwords[2:0] == 0 && completion_dwords != 0;

    wire [3:0] remaining = extent[lane] - lane_halves[lane];
    wire [2:0] expected_index = start_low[lane] + lane_halves[lane][2:0];
    wire header_ok = rx_header_shape_ok && rx_requester_ok && our_tag && live[rx_owner] &&
        lane_live[lane] && extent[lane] > lane_halves[lane] &&
        rx_tlp[43:32] == {4'd0,remaining,4'd0} && rx_tlp[70:68] == expected_index &&
        completion_halves <= {1'b0,remaining};
    wire body_ok = !rx_sop && !rx_error && rx_eop == (packet_halves <= 2);
    wire [3:0] count = header || packet_halves == 1 ? 4'd1 : 4'd2;
    wire accepted_header = header && header_ok;
    wire accepted_body = body && body_ok;
    wire accepted = accepted_header || accepted_body;
    wire malformed = (header && !header_ok) || (body && !body_ok);
    // Retain the existing registered rejection cut. A bad beat writes no
    // RAM, updates no per-tag accounting and cannot trigger a handoff.
    logic reject;
    always_ff @(posedge clk or negedge reset_n)
        if (!reset_n) reject <= 0;
        else reject <= malformed;

    logic [WRITE_WINDOW_BITS-1:0] outstanding_writes;
    logic fence_ready, commit_final, commit_active, store_valid;
    logic [255:0] store_data;
    logic [31:0] store_strobe;
    logic address_sent, data_sent;
    line_count_t write_beats, writes_issued, writes_replied;
    // AW/W may move to the following complete group while responses to
    // the previous one drain. Only ordered B responses release RAM or the
    // descriptor. The existing 12-credit cap is global across all groups.
    bank_t write_head;
    logic [3:0] commit_live;
    logic [WATCH_BITS-1:0] commit_watchdog [4];
    wire prepare_commit = state == TRANSFER && ready_bank[write_head] &&
                          !commit_live[write_head] && !commit_active;
    wire store_register_free = commit_active && !store_valid;
    wire prepare_store = store_register_free && writes_issued < write_beats &&
                         outstanding_writes < WRITE_WINDOW_BITS'(WRITE_CREDITS) && state != QUARANTINE;
    wire writing = commit_active && store_valid;
    wire accepted_address = address_sent || (mem_request.awvalid && mem_response.awready);
    wire accepted_data = data_sent || (mem_request.wvalid && mem_response.wready);
    wire accepted_write = writing && accepted_address && accepted_data;
    wire retired_write = mem_request.bready && mem_response.bvalid;
    wire response_error = mem_response.bresp != 0;
    wire bad_b = retired_write && (response_error || mem_response.bid != WRITE_ID);

    wire last_store = accepted_write && writes_issued + 1'b1 == write_beats;
    wire commit_done = retired_write && writes_replied + 1'b1 == bank_lines[head];
    wire [3:0] deadline;
    wire commit_timeout = |deadline;


    wire failure = !online || timeout_fault || bad_b || commit_timeout || reject;
    wire handoff = prepare_commit && !failure && !malformed;
    assign cmd_ready = reset_n && state == IDLE && slot_granted && !reject;
    assign slot_held = state != IDLE;
    assign read_offer = tx_active;
    assign read_valid = read_offer && !failure;
    assign done_valid = terminal_pending;
    assign quarantine = state == QUARANTINE || reject;

    always_comb begin
        mem_request = '0;
        mem_request.awvalid = writing && !address_sent;
        mem_request.awaddr = {33'd0, mem_bank, 4'd0, dest_page, dest_beat, 5'd0};
        mem_request.awid = WRITE_ID;
        mem_request.wvalid = writing && !data_sent;
        mem_request.wdata = store_data;
        mem_request.bready = fence_ready;
        mem_request.wstrb = store_strobe;
    end
    // Each completed AW/W pair opens one response credit. B-ready is the
    // registered nonempty flag, updated on the same edges as the counters.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            outstanding_writes <= 0;
            fence_ready <= 0;
        end else case ({accepted_write, retired_write})
            2'b10: begin
                outstanding_writes <= outstanding_writes + 1'b1;
                fence_ready <= 1;
            end
            2'b01: begin
                outstanding_writes <= outstanding_writes - 1'b1;
                fence_ready <= outstanding_writes != 1;
            end
            default: begin end
        endcase
    end


    // A response bank has no reader until the final delayed RAM write.
    // A simultaneous write to the other receiving bank never touches head.
    bank_t captured_bank;
    half_index_t captured_index;
    logic [127:0] captured_low, captured_high;
    logic captured_low_valid, capture_high;
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            captured_low_valid <= 0;
            capture_high <= 0;
        end else begin
            captured_low_valid <= accepted && state == TRANSFER && !failure;
            capture_high <= accepted_body && count == 2 && state == TRANSFER && !failure;
        end
    end
    always_ff @(posedge clk) begin
        captured_bank <= rx_bank;
        captured_index <= planned_start[lane] + half_index_t'(lane_halves[lane]);
        captured_low <= rx_sop ? rx_tlp[255:128] : rx_tlp[127:0];
        captured_high <= rx_tlp[255:128];
    end
    wire captured_odd = captured_index[0];
    wire [L-1:0] captured_line = captured_index[L:1];
    wire [L-1:0] next_line = captured_line + 1'b1;
    wire [L+1:0] even_address = {captured_bank, (captured_odd ? next_line : captured_line)};
    wire [L+1:0] odd_address = {captured_bank, captured_line};
    wire [L+1:0] read_address = {write_head, writes_issued[L-1:0]};
    wire write_even = captured_odd ? capture_high : captured_low_valid;
    wire write_odd = captured_odd ? captured_low_valid : capture_high;
    wire [127:0] even_data = captured_odd ? captured_high : captured_low;
    wire [127:0] odd_data = captured_odd ? captured_low : captured_high;
    for (genvar word = 0; word < 4; word++) begin : payload_words
        (* ramstyle = "M20K, no_rw_check" *) logic [31:0] even_ram [0:4*GROUP_LINES-1];
        (* ramstyle = "M20K, no_rw_check" *) logic [31:0] odd_ram [0:4*GROUP_LINES-1];
        logic [31:0] read_even, read_odd;

        always_ff @(posedge clk) begin
            if (write_even)
                even_ram[even_address] <= even_data[word*32+:32];
            if (write_odd)
                odd_ram[odd_address] <= odd_data[word*32+:32];
            if (store_register_free) begin
                read_even <= even_ram[read_address];
                read_odd <= odd_ram[read_address];
            end
        end
        assign store_data[word*32+:32] = read_even;
        assign store_data[128+word*32+:32] = read_odd;
    end

    always_ff @(posedge clk) begin
        if (store_register_free)
            store_strobe <= commit_final && writes_issued + 1'b1 == write_beats ? tail_strobe : '1;
    end


    // Descriptor shape, wrap, grant, native addresses and byte strobes use
    // the Trial 35 bounds. All reads are still <=128 B and do not cross RCB.
    always_ff @(posedge clk) begin
        if (state == IDLE) begin
            mem_bank <= cmd_bank;
            dest_page <= SLOT_COUNT == 3 && cmd_slot == SLOT_BITS'(2) ? 4'd8 : {3'd0, cmd_slot[0]};
            dest_beat <= 0;
            descriptor_address_ok <= !command_wraps;
            descriptor_span_ok <= span_fits;
            descriptor_shape_ok <= int'(cmd_slot) < SLOT_COUNT && cmd_host_base != 0 &&
                                   cmd_host_base[4:0] == 0 && cmd_length != 0 && cmd_length <= MAX_PACKET;
            descriptor_online <= link_up && bus_master && config_valid;
            for (int byte_lane = 0; byte_lane < 32; byte_lane++)
                tail_strobe[byte_lane] <= cmd_length[4:0] == 0 || 5'(byte_lane) < cmd_length[4:0];

        end else if (accepted_write) dest_beat <= dest_beat + 1'b1;
    end

    // The oldest B fence retires independently of AW/W, including
    // on a cycle which starts a younger group. Keep an absolute,
    // nonrenewable deadline from each handoff until its final B.
    for (genvar k=0; k<4; k++) begin : bank_fence
        assign deadline[k] = commit_live[k] && commit_watchdog[k] == WATCH_BITS'(STORE_TIMEOUT);
        always_ff @(posedge clk or negedge reset_n) begin
            if (!reset_n) begin
                commit_live[k] <= 0;
                commit_watchdog[k] <= 0;
            end else if (handoff && write_head == bank_t'(k)) begin
                commit_live[k] <= 1;
                commit_watchdog[k] <= 0;
            end else if (commit_done && head == bank_t'(k)) begin
                commit_live[k] <= 0;
            end else if (commit_live[k] && !deadline[k]) begin
                commit_watchdog[k] <= commit_watchdog[k] + 1'b1;
            end
        end
    end
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) writes_replied <= 0;
        else if (commit_done) writes_replied <= 0;
        else if (retired_write) writes_replied <= writes_replied + 1'b1;
    end

    // Advance the writer only after the final complete AW/W handshake.
    // A presented partial pair remains stable, even under quarantine.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            write_head <= 0;
            write_beats <= 0;
            writes_issued <= 0;
            store_valid <= 0;
            address_sent <= 0;
            data_sent <= 0;
            commit_active <= 0;
            commit_final <= 0;
        end else if (state == IDLE) begin
            write_head <= 0;
        end else if (handoff) begin
            commit_active <= 1;
            commit_final <= final_bank[write_head];
            write_beats <= bank_lines[write_head];
            writes_issued <= 0;
            store_valid <= 0;
            address_sent <= 0;
            data_sent <= 0;
        end else if (commit_active) begin
            address_sent <= accepted_address;
            data_sent <= accepted_data;
            if (prepare_store && !failure && !malformed) store_valid <= 1;
            if (accepted_write) begin
                store_valid <= 0;
                writes_issued <= writes_issued + 1'b1;
                address_sent <= 0;
                data_sent <= 0;
                if (last_store) begin
                    write_head <= write_head + 1'b1;
                    commit_active <= 0;
                end
            end
        end
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= IDLE;
            status <= OK;
            terminal_pending <= 0;
            issued_any <= 0;
            tx_active <= 0;
            occupied <= 0;
            ready_bank <= 0;
            live <= 0;
            started <= 0;
            first_reply <= 0;
            lane_live <= 0;
            packet_halves <= 0;
            head <= 0;
            tail <= 0;
        end else begin
            if (terminal_pending && done_ready) terminal_pending <= 0;
            if (state != QUARANTINE && reject) begin
                state <= QUARANTINE;
                terminal_pending <= state != IDLE;
                status <= BAD_COMPLETION;
                tx_active <= 0;
            end else case (state)
                IDLE: if (cmd_valid && cmd_ready) begin
                    state <= CHECK_DESCRIPTOR;
                    status <= OK;
                    issued_any <= 0;
                    head <= 0;
                    tail <= 0;
                    source_line <= cmd_host_base[63:5];
                    source_left <= padded_length[31:5];
                end
                CHECK_DESCRIPTOR: begin
                    if (!descriptor_shape_ok || !descriptor_address_ok || !descriptor_span_ok ||
                        !descriptor_online || !online) begin
                        status <= (!descriptor_shape_ok || !descriptor_address_ok || !descriptor_span_ok)
                                  ? BAD_RANGE : OFFLINE;
                        terminal_pending <= 1;
                        state <= COMPLETE;
                    end else state <= TRANSFER;
                end
                TRANSFER: if (failure) begin
                    status <= bad_b ? DDR_ERROR : !online ? OFFLINE : TIMEOUT;
                    terminal_pending <= 1;
                    tx_active <= 0;
                    state <= issued_any ? QUARANTINE : COMPLETE;
                    if (!issued_any) begin
                        live <= 0;
                        occupied <= 0;
                    end
                end else begin
                    if (allocate) begin
                        occupied[tail] <= 1;
                        ready_bank[tail] <= 0;
                        final_bank[tail] <= source_left == 27'(next_total);
                        bank_lines[tail] <= next_total;
                        window_bank[tail[0]] <= tail;
                        live[tail[0]] <= 1;
                        started[tail[0]] <= 0;
                        first_reply[tail[0]] <= 0;
                        group_left[tail[0]] <= {next_total,1'b0};
                        tx_lane <= {tail[0],{(TAG_BITS-1){1'b0}}};
                        sent_lines <= 0;
                        tx_left <= next_total;
                        tx_active <= 1;
                        tail <= tail + 1'b1;
                    end
                    if (read_issue) begin
                        issued_any <= 1;
                        started[tx_owner] <= 1;
                        lane_live[tx_lane] <= 1;
                        extent[tx_lane] <= {request_lines,1'b0};
                        start_low[tx_lane] <= {source_line[1:0],1'b0};
                        lane_halves[tx_lane] <= 0;
                        planned_start[tx_lane] <= half_index_t'(sent_lines << 1);
                        sent_lines <= sent_lines + line_count_t'(request_lines);
                        tx_left <= tx_left - line_count_t'(request_lines);
                        source_left <= source_left - 27'(request_lines);
                        source_line <= source_line + 59'(request_lines);
                        tx_active <= tx_left != line_count_t'(request_lines);
                        tx_lane <= tx_lane + 1'b1;
                    end
                    if (accepted) begin
                        lane_halves[lane] <= lane_halves[lane] + count;
                        group_left[rx_owner] <= group_left[rx_owner] - half_count_t'(count);
                        if (accepted_header) begin
                            response_lane <= lane;
                            first_reply[rx_owner] <= 1;
                            packet_halves <= completion_halves[3:0] - 1'b1;
                        end else begin
                            packet_halves <= packet_halves - count;
                            if (count == remaining) lane_live[lane] <= 0;
                            if (group_left[rx_owner] == half_count_t'(count)) begin
                                live[rx_owner] <= 0;
                                ready_bank[rx_bank] <= 1;
                            end
                        end
                    end
                    if (commit_done) begin
                        occupied[head] <= 0;
                        ready_bank[head] <= 0;
                        head <= head + 1'b1;
                        if (final_bank[head] && !malformed) begin
                            state <= COMPLETE;
                            terminal_pending <= 1;
                            status <= OK;
                        end
                    end
                end
                COMPLETE: if (terminal_pending && done_ready) state <= IDLE;
                QUARANTINE: begin end
                default: begin
                    state <= QUARANTINE;
                    tx_active <= 0;
                end
            endcase
        end
    end

`ifndef SYNTHESIS
    initial begin
        assert (READ_TAGS == 8 || READ_TAGS == 16);
        assert (RECEIVE_TIMEOUT >= COMPLETION_TIMEOUT);
    end
    always @(posedge clk) if (reset_n) begin
        if (read_issue) assert (read_valid && !lane_live[tx_lane] && live[tx_owner]);
        if (handoff) assert (occupied[write_head] && !commit_active && !commit_live[write_head] &&
                              (!live[write_head[0]] || window_bank[write_head[0]] != write_head));
        if (captured_low_valid) assert (occupied[captured_bank] && !commit_live[captured_bank]);
        if (state == TRANSFER && retired_write) assert (occupied[head] && commit_live[head]);
        if (store_valid) assert (commit_active && occupied[write_head] && commit_live[write_head]);
        if (commit_done && state == TRANSFER) assert (!commit_active || write_head != head);
        assert (outstanding_writes <= WRITE_WINDOW_BITS'(WRITE_CREDITS));
        if (accepted && state == TRANSFER && !failure) begin
            assert (occupied[rx_bank] && !ready_bank[rx_bank] && lane_live[lane]);
            assert (remaining >= count && group_left[rx_owner] >= half_count_t'(count));
        end
        if (done_valid && status == OK)
            assert (!commit_active && commit_live == 0 && !tx_active && occupied == 0 && live == 0 && lane_live == 0 && !fence_ready);
    end
`endif
endmodule
