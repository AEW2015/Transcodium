`timescale 1ns/1ps
// One tightly packed I420 input, with whole 32-byte beats and a 128-byte
// MRd limit. Each tag reserves four lines until they leave in issue order.
// PCIE4CE can straddle a new completion onto the upper half of a tail.
module i421_read_window #(
    parameter integer REQUESTS = 2,
    parameter integer FRAME_BYTES = 3133440,
    localparam integer T = $clog2(REQUESTS),
    localparam integer C = $clog2(FRAME_BYTES/32 + 1)
) (
    input logic clk, reset, start,
    input logic [63:0] start_address,
    output logic active, fault, pending,
    output logic issue_valid, input logic issue_ready,
    output logic [63:5] issue_address,
    output logic [2:0] issue_lines,
    output logic [7:0] issue_tag,
    input logic rc_valid,
    input logic [255:0] rc_data,
    input logic [42:0] rc_user,
    output logic out_valid, out_last, input logic out_ready,
    output logic [255:0] out_data
);
    localparam logic [C-1:0] LINES = C'(FRAME_BYTES/32);
    localparam logic [REQUESTS-1:0] ONE = REQUESTS'(1);
    logic [C-1:0] remaining, undelivered;
    logic [T-1:0] head, tail;
    logic [1:0] output_line;
    logic [REQUESTS-1:0] busy, complete;
    logic [REQUESTS-1:0][2:0] length, used;
    logic [REQUESTS-1:0][6:0] address_low;
    (* ram_style = "distributed" *) logic [255:0] lines [0:REQUESTS*4-1];

    wire [2:0] boundary = 3'd4 - {1'b0,issue_address[6:5]};
    assign issue_lines = remaining < C'(boundary) ? 3'(remaining) : boundary;
    assign issue_tag = 8'(tail);
    assign issue_valid = active && remaining != 0 && !busy[tail] && !complete[tail];
    assign pending = |busy;
    wire issued = issue_valid && issue_ready;
    assign out_valid = active && complete[head] && !fault;
    assign out_data = lines[{head,output_line}];
    assign out_last = undelivered == 1;
    wire consumed = out_valid && out_ready;
    wire retire = consumed && {1'b0,output_line} + 1'b1 == length[head];

    // The 12-byte header leaves either 20 or 4 initial payload bytes.
    // Every following beat completes exactly one 32-byte line. All legal
    // fragments are multiples of 32, including splits at a 64-byte RCB.
    logic open_packet, upper_layout, final_packet, owned;
    logic [T-1:0] tag;
    logic [1:0] index;
    logic [2:0] left;
    logic [159:0] prefix;
    wire lower_start = !open_packet && rc_user[32];
    wire upper_start = rc_user[33] || (open_packet && rc_user[32]);
    wire has_start = lower_start || upper_start;
    wire [95:0] header = upper_start ? rc_data[223:128] : rc_data[95:0];
    wire [T-1:0] new_tag = header[64+:T];
    wire tagged_owner = header[71:64] == 8'(new_tag) && busy[new_tag] && header[15:12] != 4'd6;
    wire [2:0] chunks = header[37:35];
    wire [2:0] expected = length[new_tag] - used[new_tag];
    wire [6:0] expected_low = address_low[new_tag] + 7'(used[new_tag]);
    wire header_good = tagged_owner && header[15:12] == 0 && header[46:38] == 0 &&
                       header[34:32] == 0 && chunks != 0 && chunks <= expected &&
                       header[30] == (chunks == expected) &&
                       header[28:16] == {5'd0,expected,5'd0} && header[11:0] == {expected_low,5'd0};
    wire packet_end = rc_user[34];
    wire [31:0] want_mask = !open_packet ? 32'hfffff000 :
                              !packet_end ? 32'hffffffff :
                              upper_layout ? 32'h0fffffff :
                              upper_start ? 32'hf0000fff : 32'h00000fff;
    wire malformed = rc_user[42] || rc_user[38] || rc_user[33] ||
                     (!open_packet && !lower_start) ||
                     (upper_start && (!packet_end || upper_layout || !open_packet)) ||
                     packet_end != (open_packet && left == 1) ||
                     (packet_end && rc_user[37:35] != (upper_layout ? 3'd6 : 3'd2)) ||
                     rc_user[31:0] != want_mask || (has_start && !header_good);
    // Failed requests still own their real terminal response. A short
    // error completion can be wholly contained in one beat. A foreign
    // tag cannot release another request during reset or FLR drain.
    wire lower_terminal = rc_valid && packet_end && (open_packet ?
                          (owned && final_packet) : (lower_start && busy[rc_data[64+:T]] &&
                           rc_data[71:64] == 8'(rc_data[64+:T]) && rc_data[15:12] != 6 && rc_data[30]));
    wire upper_terminal = rc_valid && upper_start && rc_user[38] && tagged_owner && header[30];
    wire [REQUESTS-1:0] terminals =
        (lower_terminal ? (ONE << (open_packet ? tag : rc_data[64+:T])) : '0) |
        (upper_terminal ? (ONE << new_tag) : '0);

    always_ff @(posedge clk) begin
        if (rc_valid && open_packet && owned) begin
            lines[{tag,index}] <= upper_layout ? {rc_data[223:0],prefix[31:0]} :
                                                  {rc_data[95:0],prefix};
        end
        if (reset || start) begin
            open_packet <= 0;
            fault <= 0;
        end else if (rc_valid) begin
            if (malformed) fault <= 1;
            if (has_start) begin
                open_packet <= upper_start ? !rc_user[38] : !packet_end;
                upper_layout <= upper_start;
                owned <= tagged_owner;
                tag <= new_tag;
                final_packet <= header[30];
                left <= chunks;
                index <= 2'(used[new_tag]);
            end else begin
                open_packet <= open_packet && !packet_end;
                left <= left - 1'b1;
                index <= index + 1'b1;
            end
            if (upper_start || (!has_start && upper_layout)) prefix <= {128'd0,rc_data[255:224]};
            else prefix <= rc_data[255:96];
        end
    end

    always_ff @(posedge clk) begin
        if (reset || start) begin
            active <= start && !reset;
            head <= 0;
            tail <= 0;
            busy <= 0;
            complete <= 0;
            issue_address <= start_address[63:5];
            output_line <= 0;
            remaining <= LINES;
            undelivered <= LINES;
        end else begin
            busy <= (busy | (issued ? ONE << tail : '0)) & ~terminals;
            complete <= (complete | terminals) & ~(retire ? ONE << head : '0);
            if (issued) begin
                issue_address <= issue_address + 59'(issue_lines);
                remaining <= remaining - C'(issue_lines);
                tail <= tail + 1'b1;
            end
            if (consumed) begin
                output_line <= retire ? 0 : output_line + 1'b1;
                undelivered <= undelivered - 1'b1;
                if (retire) head <= head + 1'b1;
                if (out_last) active <= 0;
            end
        end
    end
    for (genvar i=0; i<REQUESTS; i++) begin : slot
        always_ff @(posedge clk) begin
            if (issued && tail == T'(i)) begin
                length[i] <= issue_lines;
                address_low[i] <= issue_address[11:5];
                used[i] <= 0;
            end else if (rc_valid && has_start && tagged_owner && new_tag == T'(i))
                used[i] <= used[i] + chunks;
        end
    end
endmodule
