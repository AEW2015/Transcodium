`timescale 1ns/1ps

// One ordered host packet with multiple tagged 128-byte reads in flight.
// Each credit reserves its complete response buffer until ordered delivery.
module packet_dma_read_window #(
    parameter int REQUESTS = 8,
    localparam int TAG_BITS = $clog2(REQUESTS)
) (
    input  logic clk, reset,
    input  logic start,
    input  logic [63:0] start_address,
    input  logic [31:0] start_bytes,
    output logic done, error,

    output logic issue_valid,
    input  logic issue_ready,
    output logic [63:0] issue_address,
    output logic [7:0] issue_length,
    output logic [7:0] issue_tag,

    input  logic rc_valid,
    input  logic [255:0] rc_data,
    input  logic [42:0] rc_user,
    output logic rc_pending, rc_terminal,

    output logic out_valid, out_last,
    input  logic out_ready,
    output logic [255:0] out_data,
    output logic [31:0] out_keep
);
    if (REQUESTS != 2 && REQUESTS != 4 && REQUESTS != 8) begin : invalid_window
        initial $fatal(1, "packet read window must contain 2, 4 or 8 requests");
    end

    logic active, offer, faulted, discard;
    logic [63:0] next_address;
    logic [31:0] unissued_bytes, undelivered_bytes;
    logic [7:0] offered_bytes;
    logic [TAG_BITS-1:0] head, tail;
    logic [TAG_BITS:0] pending;
    logic [REQUESTS-1:0] allow_request, awaiting_completion, terminal;
    logic [REQUESTS-1:0] slot_valid, slot_done, slot_error;
    logic [REQUESTS-1:0][255:0] slot_data;
    logic [REQUESTS-1:0][31:0] slot_keep;
    logic [REQUESTS-1:0] owns_lower, owns_upper;
    logic open_completion;
    logic [7:0] open_tag;
    wire new_lower = rc_user[32] && !open_completion;
    wire new_upper = rc_user[33] || (rc_user[32] && open_completion);
    wire has_lower = open_completion || new_lower;
    wire [7:0] lower_tag = new_lower ? rc_data[71:64] : open_tag;
    wire [7:0] upper_tag = rc_data[199:192];
    wire bad_framing = rc_user[42] || !has_lower ||
        (rc_user[33] && (!rc_user[32] || open_completion)) ||
        (new_upper && (!rc_user[34] || rc_user[37:35] > 3)) ||
        (rc_user[38] && (!new_upper || rc_user[41:39] < 6));
    wire unknown_tag = rc_valid && ((has_lower && !(|owns_lower)) || (new_upper && !(|owns_upper)));
    wire received_error = |(slot_done & slot_error);
    wire issue_fire = issue_valid && issue_ready;
    wire retire = active && slot_done[head];
    wire [7:0] to_boundary = 8'd128 - {1'b0, next_address[6:0]};
    wire [7:0] logical_bytes = unissued_bytes < 32'(to_boundary) ? 8'(unissued_bytes) : to_boundary;
    wire [31:0] delivered = out_last ? undelivered_bytes : 32'd32;

    assign issue_valid = !reset && offer;
    assign rc_pending = |awaiting_completion;
    assign rc_terminal = |terminal;
    assign out_valid = !reset && active && !discard && slot_valid[head];
    assign out_last = undelivered_bytes <= 32;
    assign out_data = slot_data[head];
    assign out_keep = slot_keep[head];

    // RC straddle allows the tail of one completion and the head of
    // another on a single cycle. Normalize a lone upper fragment to lane 0.
    for (genvar slot = 0; slot < REQUESTS; slot++) begin : receives
        logic [255:0] routed_data;
        logic [42:0] routed_user;
        assign owns_lower[slot] = has_lower && awaiting_completion[slot] && lower_tag == 8'(slot);
        assign owns_upper[slot] = new_upper && awaiting_completion[slot] && upper_tag == 8'(slot);
        always_comb begin
            routed_data = rc_data;
            routed_user = rc_user;
            if (owns_upper[slot] && !owns_lower[slot]) begin
                routed_data = {128'd0, rc_data[255:128]};
                routed_user = 0;
                routed_user[15:0] = rc_user[31:16];
                routed_user[32] = 1;
                routed_user[34] = rc_user[38];
                routed_user[37:35] = rc_user[41:39] - 3'd4;
            end else if (new_upper && !owns_upper[slot]) begin
                routed_data[255:128] = 0;
                routed_user[31:16] = 0;
                routed_user[32] = new_lower;
                routed_user[33] = 0;
                routed_user[41:38] = 0;
            end
            routed_user[42] = bad_framing;
        end

        packet_dma_read_rc receiver (
            .clk, .reset, .request_start(issue_fire && tail == TAG_BITS'(slot)),
            .request_ready(allow_request[slot]), .request_low_address(issue_address[11:0]),
            .request_padded_bytes(issue_length), .request_logical_bytes(offered_bytes),
            .rc_valid(active && rc_valid && (owns_lower[slot] || owns_upper[slot])),
            .rc_half(owns_upper[slot] && !owns_lower[slot]),
            .rc_data(routed_data), .rc_user(routed_user), .rc_pending(awaiting_completion[slot]),
            .out_valid(slot_valid[slot]), .out_last(), .out_ready(active && head == TAG_BITS'(slot) && (discard || out_ready)),
            .out_data(slot_data[slot]), .out_keep(slot_keep[slot]),
            .result_valid(slot_done[slot]), .result_error(slot_error[slot]),
            .result_ready(active && head == TAG_BITS'(slot)), .telemetry_rc_terminal(terminal[slot])
        );
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            active <= 0;
            offer <= 0;
            done <= 0;
            error <= 0;
            open_completion <= 0;
            open_tag <= 0;
        end else begin
            done <= 0;
            if (rc_valid) begin
                if (new_upper) begin
                    open_completion <= !rc_user[38];
                    open_tag <= upper_tag;
                end else if (has_lower) begin
                    open_completion <= !rc_user[34];
                    open_tag <= lower_tag;
                end
            end
            if (start) begin
                active <= 1;
                faulted <= 0;
                discard <= 0;
                error <= 0;
                pending <= 0;
                head <= 0;
                tail <= 0;
                next_address <= start_address;
                unissued_bytes <= start_bytes;
                undelivered_bytes <= start_bytes;
            end else if (active) begin
                if ((rc_valid && bad_framing) || unknown_tag || received_error) faulted <= 1;
                if (!offer && !faulted && !received_error && !unknown_tag &&
                    unissued_bytes != 0 && allow_request[tail]) begin
                    offer <= 1;
                    issue_address <= next_address;
                    offered_bytes <= logical_bytes;
                    issue_length <= (logical_bytes + 8'd31) & 8'he0;
                    issue_tag <= 8'(tail);
                end
                if (issue_fire) begin
                    offer <= 0;
                    tail <= tail + 1'b1;
                    next_address <= next_address + 64'(issue_length);
                    unissued_bytes <= unissued_bytes - 32'(offered_bytes);
                end
                if (retire) begin
                    head <= head + 1'b1;
                    if (slot_error[head]) discard <= 1;
                end
                case ({issue_fire, retire})
                    2'b10: pending <= pending + 1'b1;
                    2'b01: pending <= pending - 1'b1;
                    default: ;
                endcase
                if (out_valid && out_ready) undelivered_bytes <= undelivered_bytes - delivered;
                if (!offer && pending == 0 && (faulted || unissued_bytes == 0)) begin
                    active <= 0;
                    done <= 1;
                    error <= faulted || undelivered_bytes != 0;
                end
            end
        end
    end
endmodule
