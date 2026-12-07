`timescale 1ns/1ps

// Private one-beat-per-cycle RC receive window. Framing and owner progress
// feed back at beat rate. Descriptor errors are adjudicated independently.
module packet_dma_read_rc #(
    parameter int MAX_RX_REQUEST = 128,
    localparam int LENGTH_BITS = $clog2(MAX_RX_REQUEST + 1)
) (
    input  logic         clk, reset,
    input  logic         request_start,
    output logic         request_ready,
    input  logic [11:0]  request_low_address,
    input  logic [LENGTH_BITS-1:0] request_padded_bytes, request_logical_bytes,
    input  logic         rc_valid, rc_half,
    input  logic [255:0] rc_data,
    input  logic [42:0]  rc_user,
    output logic         rc_pending,
    output logic         out_valid, out_last,
    input  logic         out_ready,
    output logic [255:0] out_data,
    output logic [31:0]  out_keep,
    output logic         result_valid, result_error,
    output logic         telemetry_rc_terminal,
    input  logic         result_ready
);
    typedef enum logic [2:0] {IDLE, RECEIVE, SETTLE, OUTPUT, DONE} state_t;
    state_t state;
    logic [11:0] low_address;
    localparam int DWORD_BITS = LENGTH_BITS - 2;
    localparam int ROW_BITS = $clog2(MAX_RX_REQUEST / 32);
    typedef logic [ROW_BITS-1:0] row_t;
    logic [LENGTH_BITS-1:0] logical_left;
    logic [DWORD_BITS-1:0] request_words;
    row_t output_index;

    logic captured_valid, captured_half, verify_valid;
    logic [255:0] captured_data;
    logic [42:0] captured_user;
    logic [7:0] full_keep, empty_keep;
    logic [6:0] words_seen, part_seen;
    logic [DWORD_BITS-1:0] part_words;
    logic part_open, part_final, part_foreign;
    logic owner_known;
    logic [7:0] owner_tag;
    logic sticky_failure, verify_framing;

    wire [95:0] lower_head = captured_data[95:0];
    wire [95:0] upper_head = captured_data[223:128];
    wire lower_starts = captured_user[32] && !part_open;
    wire upper_starts = captured_user[33] || (captured_user[32] && part_open);
    wire lower_ends = captured_user[34];
    wire upper_ends = captured_user[38];
    wire [2:0] lower_end = lower_ends ? captured_user[37:35] : 3'd7;
    wire [2:0] upper_end = upper_ends ? captured_user[41:39] : 3'd7;

    wire lower_open = part_open || lower_starts;
    wire lower_open_after = lower_open && !lower_ends;
    wire lower_final = lower_starts ? lower_head[30] : part_final;
    wire lower_foreign = lower_starts ?
        ((owner_known && owner_tag != lower_head[71:64]) || lower_head[15:12] == 4'd6) : part_foreign;
    wire lower_adopts_tag = lower_starts && !owner_known && !lower_foreign;
    wire lower_retires = lower_ends && lower_open && lower_final && !lower_foreign;
    wire upper_foreign = upper_head[15:12] == 4'd6 ||
        (owner_known && owner_tag != upper_head[71:64]) ||
        (lower_adopts_tag && lower_head[71:64] != upper_head[71:64]);
    wire upper_adopts_tag = upper_starts && !owner_known && !lower_adopts_tag && !upper_foreign;
    wire upper_retires = upper_starts && upper_ends && upper_head[30] && !upper_foreign;
    wire next_open = upper_starts ? !upper_ends : lower_open_after;
    wire retire = (lower_retires || upper_retires) && !next_open;

    wire [7:0] lower_payload, incoming_full, incoming_empty;
    // A separately routed upper fragment arrives in the low four lanes.
    wire [7:0] lower_scope = upper_starts || captured_half ? 8'h0f : 8'hff;
    for (genvar lane = 0; lane < 8; lane++) begin : masks
        assign lower_payload[lane] = lower_scope[lane] &&
                                      (!lower_starts || lane >= 3) && lane <= lower_end;
        assign incoming_full[lane] = &rc_user[lane*4 +: 4];
        assign incoming_empty[lane] = ~|rc_user[lane*4 +: 4];
    end

    function automatic logic [3:0] count_lanes(input logic [7:0] mask);
        logic [1:0] c01, c23, c45, c67;
        logic [2:0] c03, c47;
        begin
            c01 = {1'b0,mask[0]} + {1'b0,mask[1]};
            c23 = {1'b0,mask[2]} + {1'b0,mask[3]};
            c45 = {1'b0,mask[4]} + {1'b0,mask[5]};
            c67 = {1'b0,mask[6]} + {1'b0,mask[7]};
            c03 = {1'b0,c01} + {1'b0,c23};
            c47 = {1'b0,c45} + {1'b0,c67};
            count_lanes = {1'b0,c03} + {1'b0,c47};
        end
    endfunction

    wire [7:0] lower_present = lower_payload & full_keep;
    wire [3:0] lower_count = count_lanes(lower_present);
    wire upper_payload = upper_end == 7;
    wire upper_present = upper_payload && full_keep[7];
    wire [3:0] owner_lower = lower_foreign ? 4'd0 : lower_count;
    wire owner_upper = upper_starts && !upper_foreign && upper_present;
    wire [4:0] owner_count = {1'b0,owner_lower} + {4'd0,owner_upper};
    wire [6:0] lower_base = lower_starts ? 7'd0 : part_seen;
    wire [6:0] lower_seen_after = lower_base + {3'd0,owner_lower};
    wire [DWORD_BITS-1:0] lower_words = lower_starts ? lower_head[32+:DWORD_BITS] : part_words;
    wire [7:0] words_after = {1'b0,words_seen} + {3'd0,owner_count};
    wire [7:0] upper_base = {1'b0,words_seen} + {4'd0,owner_lower};
    wire bad_lower_keep = |((lower_payload & ~full_keep) |
                            (lower_scope & ~lower_payload & ~empty_keep));
    wire bad_upper_keep = (upper_payload ? !full_keep[7] : !empty_keep[7]) ||
                           !(&empty_keep[6:4]);

    // Save each header's position and fragment length independently. A
    // malformed length never steers the feedback counters or the owner.
    typedef struct packed {
        logic present, framing, terminal, last_part, check_count;
        logic [11:0] address;
        logic [12:0] byte_count;
        logic [7:0] before_words;
        logic [DWORD_BITS-1:0] part_size;
        logic [6:0] part_count;
    } check_t;
    check_t verify_low, verify_high;
    logic [7:0] verify_words;

    function automatic logic descriptor_error(
        input check_t span, input logic [11:0] req_addr, input logic [DWORD_BITS-1:0] req_words
    );
        logic [7:0] remaining;
        logic [11:0] expected_addr;
        logic full_header_error;
        begin
            remaining = 8'(req_words) - span.before_words;
            expected_addr = req_addr + {2'b0,span.before_words,2'b0};
            full_header_error = span.before_words >= 8'(req_words) ||
                                span.part_size == 0 || 8'(span.part_size) > remaining ||
                                span.address != expected_addr ||
                                span.byte_count != {3'b0,remaining,2'b0} ||
                                span.last_part != (8'(span.part_size) == remaining);
            descriptor_error = span.framing || (span.present && full_header_error) ||
                               (span.check_count && span.part_count > 7'(span.part_size)) ||
                               (span.terminal && span.part_count != 7'(span.part_size));
        end
    endfunction

    wire verdict_failure = verify_framing || verify_words > 8'(request_words) ||
                           descriptor_error(verify_low,low_address,request_words) ||
                           descriptor_error(verify_high,low_address,request_words);

    // Lower payload is contiguous on a successful completion. Banks can
    // be written speculatively because failed transactions cannot drain.
    wire [255:0] lower_data = lower_starts ? {96'd0,captured_data[255:96]} : captured_data;
    wire [7:0] lower_valid = lower_starts ? {3'd0,lower_present[7:3]} : lower_present;
    wire [2:0] bank_start = words_seen[2:0];
    wire [255:0] data_r1 = bank_start[0] ? {lower_data[223:0],lower_data[255:224]} : lower_data;
    wire [255:0] data_r2 = bank_start[1] ? {data_r1[191:0],data_r1[255:192]} : data_r1;
    wire [255:0] bank_data = bank_start[2] ? {data_r2[127:0],data_r2[255:128]} : data_r2;
    wire [7:0] valid_r1 = bank_start[0] ? {lower_valid[6:0],lower_valid[7]} : lower_valid;
    wire [7:0] valid_r2 = bank_start[1] ? {valid_r1[5:0],valid_r1[7:6]} : valid_r1;
    wire [7:0] bank_valid = bank_start[2] ? {valid_r2[3:0],valid_r2[7:4]} : valid_r2;
    wire [ROW_BITS+2:0] upper_index = words_seen[ROW_BITS+2:0] + (ROW_BITS+3)'(lower_count);
    wire process_beat = !reset && state == RECEIVE && captured_valid;
    assign telemetry_rc_terminal = process_beat && retire;

    for (genvar bank = 0; bank < 8; bank++) begin : payload_bank
        logic [31:0] rows [MAX_RX_REQUEST/32];
        wire upper_hit = upper_starts && upper_present && upper_index[2:0] == 3'(bank);
        wire [ROW_BITS-1:0] lower_row = words_seen[ROW_BITS+2:3] + row_t'(3'(bank) < bank_start);
        wire [ROW_BITS-1:0] write_row = upper_hit ? upper_index[ROW_BITS+2:3] : lower_row;
        wire [31:0] write_data = upper_hit ? captured_data[255:224] : bank_data[bank*32 +: 32];
        always_ff @(posedge clk) if (process_beat && (upper_hit || bank_valid[bank]))
            rows[write_row] <= write_data;
        assign out_data[bank*32 +: 32] = rows[output_index];
    end

    assign request_ready = !reset && state == IDLE;
    assign rc_pending = state == RECEIVE || state == SETTLE;
    assign out_valid = !reset && state == OUTPUT;
    assign out_last = logical_left <= 32;
    assign out_keep = out_last && logical_left < 32 ?
                      (32'h1 << logical_left[4:0]) - 1'b1 : 32'hffff_ffff;
    assign result_valid = !reset && state == DONE;
    assign result_error = sticky_failure;

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            captured_valid <= 1'b0;
            verify_valid <= 1'b0;
            sticky_failure <= 1'b0;
        end else begin
            captured_valid <= state == RECEIVE && rc_valid;
            verify_valid <= process_beat;
            if (rc_valid) begin
                captured_half <= rc_half;
                captured_data <= rc_data;
                captured_user <= rc_user;
                full_keep <= incoming_full;
                empty_keep <= incoming_empty;
            end
            if (verify_valid && verdict_failure)
                sticky_failure <= 1'b1;
            case (state)
                IDLE: if (request_start) begin
                    low_address <= request_low_address;
                    request_words <= request_padded_bytes[LENGTH_BITS-1:2];
                    logical_left <= request_logical_bytes;
                    output_index <= 0;
                    words_seen <= 0;
                    part_seen <= 0;
                    part_words <= 0;
                    part_open <= 1'b0;
                    part_final <= 1'b0;
                    part_foreign <= 1'b0;
                    owner_known <= 1'b0;
                    sticky_failure <= 1'b0;
                    state <= RECEIVE;
                end
                RECEIVE: if (captured_valid) begin
                    words_seen <= words_after[6:0];
                    part_seen <= upper_starts ? {6'd0,owner_upper} : lower_seen_after;
                    part_words <= upper_starts ? upper_head[32+:DWORD_BITS] : lower_words;
                    part_open <= next_open;
                    part_final <= upper_starts ? upper_head[30] : lower_final;
                    part_foreign <= upper_starts ? upper_foreign : lower_foreign;
                    if (lower_adopts_tag || upper_adopts_tag) begin
                        owner_tag <= lower_adopts_tag ? lower_head[71:64] : upper_head[71:64];
                        owner_known <= 1'b1;
                    end

                    verify_words <= words_after;
                    verify_framing <= captured_user[42] ||
                        (captured_user[33] && (!captured_user[32] || part_open)) ||
                        (upper_starts && (!lower_ends || lower_end > 3)) ||
                        (upper_ends && (!upper_starts || upper_end < 6));
                    verify_low <= {
                        lower_starts,
                        !lower_open || bad_lower_keep ||
                            (lower_starts && (lower_end < 2 || lower_foreign ||
                             lower_head[15:12] != 0 || lower_head[46:43] != 0 || lower_head[42:32+DWORD_BITS] != 0)),
                        lower_ends && lower_open, lower_final, !lower_foreign,
                        lower_head[11:0],lower_head[28:16],{1'b0,words_seen},lower_words,lower_seen_after
                    };
                    verify_high <= {
                        upper_starts,
                        upper_starts && (lower_open_after || lower_retires || bad_upper_keep || upper_end < 6 ||
                            upper_foreign || upper_head[15:12] != 0 ||
                            upper_head[46:43] != 0 || upper_head[42:32+DWORD_BITS] != 0),
                        upper_starts && upper_ends,upper_head[30],upper_starts && !upper_foreign,
                        upper_head[11:0],upper_head[28:16],upper_base,upper_head[32+:DWORD_BITS],{6'd0,owner_upper}
                    };
                    if (retire) state <= SETTLE;
                end
                SETTLE: begin
                    if (sticky_failure || verdict_failure || verify_words != 8'(request_words)) begin
                        sticky_failure <= 1'b1;
                        state <= DONE;
                    end else state <= OUTPUT;
                end
                OUTPUT: if (out_ready) begin
                    if (out_last) state <= DONE;
                    else begin
                        logical_left <= logical_left - 32;
                        output_index <= output_index + 1'b1;
                    end
                end
                DONE: if (result_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
