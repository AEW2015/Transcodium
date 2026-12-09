// Compact one slice at a time. The low byte of either port is oldest.
module avc_uhd_tail_triplets (
    input logic clk, reset,
    input logic in_valid,
    output logic in_ready,
    input logic [23:0] in_bytes,
    input logic [1:0] in_count,
    input logic in_last, in_error,
    output logic out_valid,
    input logic out_ready,
    output logic [23:0] out_bytes,
    output logic [1:0] out_count,
    output logic out_last, out_error, idle
);
    // Two old bytes can remain after a three-byte output. One new fragment
    // contributes at most three more bytes before the next output.
    logic [39:0] pending_bytes, retained_bytes, appended_bytes;
    logic [23:0] fragment;
    logic [2:0] used, retained_count;
    logic end_pending, error_pending, delivered;

    assign idle = used == 0 && !end_pending;
    assign out_valid = !reset && (used >= 3 || end_pending);
    assign out_last = end_pending && used <= 3;
    assign out_error = out_last && error_pending;
    assign out_count = used > 3 ? 2'd3 : used[1:0];
    assign out_bytes = pending_bytes[23:0];
    assign delivered = out_valid && out_ready;
    assign in_ready = !reset && !end_pending && (used < 3 || delivered);
    assign retained_bytes = delivered ? {24'd0, pending_bytes[39:24]} : pending_bytes;
    assign retained_count = delivered ? used - 3'd3 : used;

    always_comb begin
        case (in_count)
            2'd1: fragment = {16'd0, in_bytes[7:0]};
            2'd2: fragment = {8'd0, in_bytes[15:0]};
            2'd3: fragment = in_bytes;
            default: fragment = '0;
        endcase
        case (retained_count)
            3'd0: appended_bytes = {16'd0, fragment};
            3'd1: appended_bytes = {8'd0, fragment, 8'd0};
            default: appended_bytes = {fragment, 16'd0};
        endcase
    end

    always_ff @(posedge clk) begin
        if (reset || (delivered && out_last)) begin
            pending_bytes <= '0;
            used <= '0;
            end_pending <= 0;
            error_pending <= 0;
        end else if (in_valid && in_ready) begin
            pending_bytes <= retained_bytes | appended_bytes;
            used <= retained_count + {1'b0, in_count};
            // A malformed fragment also ends this buffered slice. Admission
            // drains the input and rejects the AU before dispatching a lane.
            end_pending <= in_last || in_error;
            error_pending <= in_error;
        end else if (delivered) begin
            pending_bytes <= retained_bytes;
            used <= retained_count;
        end
    end
endmodule
