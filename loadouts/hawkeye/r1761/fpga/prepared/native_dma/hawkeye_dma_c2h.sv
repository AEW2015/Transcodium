// Copy an owned, fenced AV1 output to a kernel DMA allocation and post the
// marker last in the same ordering domain. Acknowledge completion only after
// the host observes the marker and consumes the bytes.
module hawkeye_dma_c2h #(
    parameter bit DUAL_SLOT = 0,
    parameter int WATCHDOG_LIMIT = 4096,
    parameter logic [31:0] MAX_RESULT = 32'h004c0000,
    parameter bit READ_BURST = 1,
    parameter bit REGISTER_RID_MATCH = 0,
    parameter bit CAPTURED_MARKER_LINES = 0,
    parameter bit CAPTURE_OUTSTANDING_ON_STOP = 0,
    parameter bit REGISTER_POST_ADVANCE = 0,
    parameter bit QUARANTINING_CDC = 0,
    parameter bit CHECK_BEFORE_OFFER = 0,
    parameter bit THIRD_SLOT = 0
) (
    input logic clk, reset_n, link_up, bus_master, config_valid,
    input logic [15:0] requester_id, requester_id_next,
    input logic cmd_valid, lease_granted, lease_bank,
    input logic [(THIRD_SLOT ? 2 : 1)-1:0] lease_slot,
    input logic [31:0] lease_length,
    input logic [27:0] lease_marker_lines,
    output logic cmd_ready, lease_held,
    input logic [63:0] cmd_host_base,
    input logic [31:0] cmd_host_span, cmd_marker,
    output logic mem_bank,
    output hawkeye_mem_pkg::mem_request_t mem_request,
    input hawkeye_mem_pkg::mem_response_t mem_response,
    output logic tx_valid, tx_sop, tx_eop, tx_offer,
    input logic tx_issue,
    output logic [1:0] tx_empty,
    output logic [255:0] tx_tlp,
    output logic done_valid, quarantine,
    input logic done_ready,
    output logic [2:0] status
);
    import hawkeye_mem_pkg::*;
    localparam logic [6:0] READ_ID = 7'h7d;
    localparam logic [2:0] OK = 0, BAD_RANGE = 1, OFFLINE = 2, TIMEOUT = 4, DDR_ERROR = 5;
    localparam int WATCH_BITS = $clog2(WATCHDOG_LIMIT + 1);
    typedef enum logic [3:0] {IDLE, READ, WAIT_DATA, SEND_FIRST, SEND_LAST, MARKER, COMPLETE, QUARANTINE, ADVANCE} state_t;
    state_t state;
    logic terminal_pending;
    logic [63:0] next_source, next_dest, marker_address;
    logic [31:0] left, marker;
    logic [15:0] request_id;
    logic [WATCH_BITS-1:0] watchdog;
    logic progress_q;
    logic [255:0] payload_buffer[16];
    logic [3:0] fill_index, send_index;
    logic [15:0] fill_slot;
    logic [4:0] gathered_beats;
    logic response_pending;
    logic [255:0] response_data;
    logic [6:0] response_id;
    logic [1:0] response_code;
    logic response_last;
    // A non-final 32-byte line always has a first and a last TX beat.
    // Capture the current upper half through the first beat. While sending
    // its last beat, select the next line's low half and hold it across any
    // stalls in SEND_FIRST. The first line bypasses this prefetch, including
    // the one-line case where the final DDR return just wrote slot zero.
    wire [127:0] following_low[16];
    for (genvar i = 0; i < 16; i++)
        assign following_low[i] = payload_buffer[(i + 1) % 16][127:0];
    logic [127:0] first_data_q, last_data_q;
    always_ff @(posedge clk) begin
        if (state == SEND_LAST)
            first_data_q <= following_low[send_index];
        last_data_q <= payload_buffer[send_index][255:128];
    end
    wire [255:0] payload = {last_data_q, (send_index == 0 ?
                            payload_buffer[0][127:0] : first_data_q)};
    // Update the private source cursor one edge after AR acceptance.
    // The next burst cannot launch until every beat has been posted.
    logic address_accepted;
    always_ff @(posedge clk or negedge reset_n)
        if (!reset_n) address_accepted <= 0;
        else address_accepted <= state == READ && mem_response.arready;

    // The burst cursor advances once per accepted AR. The posting cursor
    // advances once per issued payload. Both start at the same byte count.
    // Prepare the following burst while the current one fills and posts.
    localparam logic [31:0] BURST_BYTES = READ_BURST ? 32'd512 : 32'd32;
    logic [31:0] burst_bytes_left;
    logic [4:0] offered_beats;
    wire [31:0] prepare_bytes = state == IDLE ? lease_length : burst_bytes_left;
    always_ff @(posedge clk) begin
        if (state == IDLE) burst_bytes_left <= lease_length;
        else if (address_accepted)
            burst_bytes_left <= burst_bytes_left >= BURST_BYTES ?
                                burst_bytes_left - BURST_BYTES : 32'd0;
        if (state != READ)
            offered_beats <= !READ_BURST ? 5'd1 : prepare_bytes >= 512 ? 5'd16 :
                             5'(prepare_bytes[8:5]) + 5'(|prepare_bytes[4:0]);
    end
`ifndef SYNTHESIS
    always @(posedge clk) if (reset_n && state == READ) begin
        assert (burst_bytes_left == left);
        assert (offered_beats == (!READ_BURST ? 5'd1 : left >= 512 ? 5'd16 :
                                  5'(left[8:5]) + 5'(|left[4:0])));
    end
`endif
    logic [15:0] partial_at_slot;
    logic [31:0] partial_byte_valid;
    wire partial_burst = left < (READ_BURST ? 32'd512 : 32'd32) && |left[4:0];
    wire expected_read_last = {1'b0, fill_index} + 5'd1 == gathered_beats;
    wire response_good = response_code == 0 && response_id == READ_ID && response_last == expected_read_last;
    wire sent_last_in_burst = {1'b0, send_index} + 5'd1 == gathered_beats;

    // Private request_id tracks the live ID on every idle edge.
    // On command acceptance the snapshot uses the current, not the next, ID.
    wire [15:0] request_id_next = (state == IDLE) ? requester_id : request_id;
    logic rid_match_q;
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) rid_match_q <= 1'b1;
        else rid_match_q <= (requester_id_next == request_id_next);
    end
    wire rid_match = REGISTER_RID_MATCH ? rid_match_q : (request_id == requester_id);
    wire online = config_valid && link_up && bus_master && rid_match;
    wire [32:0] marker_offset = CAPTURED_MARKER_LINES ? {lease_marker_lines, 5'd0} :
                                ({1'b0, lease_length} + 33'd31) & ~33'd31;
    // Reserve four bytes for the marker, then round the host budget down to
    // the same 32-byte boundary used to round the payload up.
    wire [31:0] before_marker = cmd_host_span - 32'd4;
    wire [31:0] span_budget = {before_marker[31:5], 5'd0};
    // At an aligned host base, the last addressable aligned marker slot is
    // still large enough for the four-byte write.
    wire [63:0] address_budget = {~cmd_host_base[63:5], 5'd0};
    // Keep the exact one-bit lease interface unless the caller explicitly
    // supplies a physical slot from a three-way ownership ledger.
    wire [1:0] physical_slot = 2'(lease_slot);
    wire third_output = THIRD_SLOT && physical_slot == 2'd2;
    wire slot_ok = THIRD_SLOT ? physical_slot <= 2'd2 : (DUAL_SLOT || !physical_slot[0]);
    wire [32:0] expected_marker_offset = ({1'b0, lease_length} + 33'd31) & ~33'd31;
    wire third_range_ok = !third_output || (lease_length <= 32'h004c0000 &&
                                            marker_offset == expected_marker_offset);
    wire [63:0] output_offset = third_output ? 64'h01a00000 :
                                physical_slot[0] ? 64'h01500000 : 64'h01000000;
    wire range_ok = slot_ok && third_range_ok && lease_length != 0 && lease_length <= MAX_RESULT &&
                    cmd_host_base != 0 && cmd_host_base[4:0] == 0 && cmd_host_span >= 32'd4 &&
                    lease_length <= span_budget && {32'd0, lease_length} <= address_budget;
    // The M6 owner holds its accepted descriptor through CHECK, OFFER
    // and ACTIVE. Other clients can still present a command in one edge.
    logic checked_range;
    always_ff @(posedge clk) checked_range <= range_ok;
    wire accepted_range = CHECK_BEFORE_OFFER ? checked_range : range_ok;
`ifndef SYNTHESIS
    always @(posedge clk) if (CHECK_BEFORE_OFFER && reset_n && cmd_valid && cmd_ready)
        assert (checked_range == range_ok);
`endif
    wire [5:0] chunk_bytes = left < 32 ? left[5:0] : 6'd32;
    wire [3:0] words = 4'((chunk_bytes + 6'd3) >> 2);
    wire [3:0] tail_mask = 4'hf >> (3'd4 - {1'b0, chunk_bytes[1:0]});
    wire [3:0] first_be = words == 1 && chunk_bytes[1:0] != 0 ? tail_mask : 4'hf;
    wire [3:0] last_be = words == 1 ? 4'd0 : chunk_bytes[1:0] == 0 ? 4'hf : tail_mask;
    wire [31:0] header = {8'h60, 20'd0, words};
    wire last_chunk = left <= 32'd32;
    wire capture_response = mem_request.rready && mem_response.rvalid;

    assign cmd_ready = reset_n && state == IDLE && lease_granted;
    assign lease_held = state != IDLE;
    assign done_valid = terminal_pending;
    assign quarantine = state == QUARANTINE;
    assign tx_offer = state == SEND_FIRST || state == SEND_LAST || state == MARKER;
    assign tx_valid = online && tx_offer;
    // Preserve packet ownership on a link or BME fault until coordinated reset.
    // A consumer must release ownership only on an accepted EOP or reset.
    assign tx_sop = state != SEND_LAST;
    assign tx_eop = state != SEND_FIRST || words <= 4;

    always_comb begin
        mem_request = '0;
        mem_request.arvalid = state == READ;
        mem_request.araddr = next_source;
        mem_request.arid = READ_ID;
        mem_request.arlen = {3'd0, offered_beats - 5'd1};
        // An already accepted burst may provide a return on the stop edge.
        // The offline/timeout transition below still forbids publication.
        mem_request.rready = state == WAIT_DATA && (CAPTURE_OUTSTANDING_ON_STOP || online) &&
                             (QUARANTINING_CDC || !response_pending || (response_good && !expected_read_last));
        tx_tlp = '0;
        tx_empty = 0;
        case (state)
            SEND_FIRST: begin
                tx_tlp = {payload[127:0], next_dest[31:0], next_dest[63:32],
                          request_id, 8'd0, last_be, first_be, header};
                if (words <= 2) tx_empty = 1;
            end
            SEND_LAST: begin
                tx_tlp[127:0] = payload[255:128];
                tx_empty = words <= 6 ? 2'd3 : 2'd2;
            end
            MARKER: begin
                tx_tlp = {96'd0, marker, marker_address[31:0], marker_address[63:32],
                          request_id, 8'd0, 8'h0f, 32'h60000001};
                tx_empty = 1;
            end
            default: begin end
        endcase
    end

    // A final or erroneous return closes the fitted CDC on its acceptance
    // edge. The bridge cannot publish a successor while this beat retires.
`ifndef SYNTHESIS
    always @(posedge clk)
        if (reset_n && QUARANTINING_CDC && capture_response && response_pending)
            assert (response_good && !expected_read_last);
`endif

    // Decouple the PCIe-clock return FIFO from byte masking and the burst buffer.
    // A valid nonterminal beat can retire while the next beat enters this register.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n)
            response_pending <= 0;
        else
            response_pending <= capture_response;
    end

    // Losing ownership still prevents the state and every TX issue from advancing.
    // Invalid responses and loss of ownership can write only private storage.
    // Response validation still controls all progress and publication.
    // State and response_pending reset asynchronously. Each burst refills
    // every slot it can send, so the private storage needs no reset qualifier.
    always_ff @(posedge clk) begin
        // Transfer only a registered response. On a terminal fault this
        // private buffer is discarded and cannot acquire a TX grant.
        if (response_pending)
            for (int slot = 0; slot < 16; slot++)
                if (fill_slot[slot])
                    for (int lane = 0; lane < 32; lane++)
                        payload_buffer[slot][lane*8 +: 8] <=
                            !partial_at_slot[slot] || partial_byte_valid[lane] ? response_data[lane*8 +: 8] : 8'd0;
    end

    // The AR handshake fixes the requested burst extent before any R beat
    // can reach the byte buffer. Only its partial final slot needs masking.
    always_ff @(posedge clk) begin
        // A waiting AR holds both extent and length. These private masks
        // cannot be used by an R beat before the request is accepted.
        if (state == READ) begin
            partial_at_slot <= partial_burst ? 16'b1 << (offered_beats - 5'd1) : '0;
            for (int lane = 0; lane < 32; lane++)
                partial_byte_valid[lane] <= 5'(lane) < left[4:0];
        end
    end

    always_ff @(posedge clk) begin
        // response_pending records the exact handshake. Every accepted
        // response retires, advances, or enters quarantine on the next edge.
        response_data <= mem_response.rdata;
        {response_id, response_code, response_last} <= {mem_response.rid, mem_response.rresp, mem_response.rlast};
    end

    // IDLE loads all private posting fields before they can be offered.
    // The asynchronously cleared state and owner gate all external use.
    // A fault discards these private registers with the rest of the burst.
    always_ff @(posedge clk) begin
        if (state == IDLE) begin
            next_dest <= cmd_host_base;
            marker_address <= cmd_host_base + {31'd0, marker_offset};
            request_id <= requester_id;
            left <= lease_length;
            marker <= cmd_marker;
        end else if (REGISTER_POST_ADVANCE ? state == ADVANCE :
                     ((state == SEND_FIRST || state == SEND_LAST) && tx_issue && tx_eop)) begin
            next_dest <= next_dest + 64'd32;
            left <= left - {26'd0, chunk_bytes};
        end
    end

    // Advance after AR acceptance. Speculative advancement on an offline edge
    // remains private because that edge enters quarantine.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) next_source <= 0;
        else if (state == IDLE)
            next_source <= (lease_bank ? 64'h40000000 : 64'd0) + output_offset;
        else if (address_accepted)
            next_source <= next_source + 64'({gathered_beats, 5'b0});
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= IDLE;
            terminal_pending <= 0;
            status <= OK;
            mem_bank <= 0;
            watchdog <= 0;
            progress_q <= 1;
            fill_index <= 0;
            fill_slot <= 16'd1;
            send_index <= 0;
            gathered_beats <= 0;
        end else begin
            if (terminal_pending && done_ready)
                terminal_pending <= 0;
            // The elapsed count is zero when progress_q is true. After
            // the first stalled edge it is one, preserving the exact limit.
            progress_q <= state == IDLE || state == ADVANCE || (tx_valid && tx_issue) ||
                          (mem_request.arvalid && mem_response.arready) || capture_response || response_pending;
            watchdog <= progress_q ? WATCH_BITS'(1) : watchdog + 1'b1;
            if ((state == READ || state == WAIT_DATA || state == SEND_FIRST ||
                 state == SEND_LAST || state == ADVANCE || state == MARKER) &&
                (!online || (progress_q ? WATCH_BITS'(0) : watchdog) == WATCH_BITS'(WATCHDOG_LIMIT))) begin
                status <= online ? TIMEOUT : OFFLINE;
                terminal_pending <= 1;
                state <= QUARANTINE;
            end else begin
                case (state)
                    IDLE: begin
                        mem_bank <= lease_bank;
                        if (cmd_valid && cmd_ready) begin
                            status <= OK;
                            if (!accepted_range || !link_up || !bus_master || !config_valid) begin
                                status <= accepted_range ? OFFLINE : BAD_RANGE;
                                terminal_pending <= 1;
                                state <= COMPLETE;
                            end else state <= READ;
                        end
                    end
                    READ: begin
                        // Private state can be initialized during an AR
                        // stall. Only the real handshake enables a return.
                        gathered_beats <= offered_beats;
                        fill_index <= 0;
                        fill_slot <= 16'd1;
                        send_index <= 0;
                        if (mem_response.arready) state <= WAIT_DATA;
                    end
                    WAIT_DATA: if (response_pending) begin
                        if (!response_good) begin
                            status <= DDR_ERROR;
                            terminal_pending <= 1;
                            state <= QUARANTINE;
                        end else begin
                            if (expected_read_last)
                                state <= SEND_FIRST;
                            else begin
                                fill_index <= fill_index + 1'b1;
                                fill_slot <= fill_slot << 1;
                            end
                        end
                    end
                    SEND_FIRST, SEND_LAST: if (tx_valid && tx_issue) begin
                        if (tx_eop) begin
                            if (REGISTER_POST_ADVANCE)
                                state <= ADVANCE;
                            else if (last_chunk)
                                state <= MARKER;
                            else if (sent_last_in_burst)
                                state <= READ;
                            else begin
                                send_index <= send_index + 1'b1;
                                state <= SEND_FIRST;
                            end
                        end else state <= SEND_LAST;
                    end
                    // One private edge per posted TLP. The previous EOP
                    // is complete, so another producer can use this slot.
                    ADVANCE: begin
                        if (last_chunk) state <= MARKER;
                        else if (sent_last_in_burst) state <= READ;
                        else begin
                            send_index <= send_index + 1'b1;
                            state <= SEND_FIRST;
                        end
                    end
                    MARKER: if (tx_valid && tx_issue) begin
                        terminal_pending <= 1;
                        state <= COMPLETE;
                    end
                    COMPLETE: if (done_ready) state <= IDLE;
                    QUARANTINE: begin end
                    default: state <= QUARANTINE;
                endcase
            end
        end
    end
endmodule
