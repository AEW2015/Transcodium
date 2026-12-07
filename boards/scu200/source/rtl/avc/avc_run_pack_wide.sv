`timescale 1ns/1ps

// AVR1 byte packing with a one- or two-byte input. Runs may cross transfers.
// A buffered remainder keeps the source handshake independent of output stalls.
module avc_run_pack_wide (
    input logic clk, reset,
    input logic in_valid, in_last,
    input logic [1:0] in_count,
    input logic [15:0] in_data,
    output logic in_ready,
    input logic out_ready,
    output logic out_valid, out_last,
    output logic [7:0] out_data
);
    typedef enum logic [2:0] {COLLECT, LITERALS, MARKER, COUNT, VALUE} state_t;
    state_t state;
    logic [7:0] value, length;
    logic final_run, saved_last;
    logic [1:0] saved_count;
    logic [15:0] saved_data;

    wire [15:0] offered = saved_count != 0 ? saved_data : in_data;
    wire [1:0] offered_count = saved_count != 0 ? saved_count : in_count;
    wire offered_last = saved_count != 0 ? saved_last : in_last;
    wire available = saved_count != 0 || in_valid;
    wire [7:0] a = offered[7:0], b = offered[15:8];
    wire accept_first = length == 0 || (value == a && length != 255);
    wire accept_pair = accept_first && offered_count == 2 && length < 254 && a == b;
    wire [1:0] used = accept_pair ? 2 : {1'b0, accept_first};
    wire [7:0] new_length = length + 8'(used);
    wire last_consumed = offered_last && used == offered_count;
    wire final_byte = state == VALUE || (state == LITERALS && length == 1);

    assign in_ready = !reset && state == COLLECT && saved_count == 0;
    assign out_valid = !reset && state != COLLECT;
    assign out_last = out_valid && final_run && final_byte;
    assign out_data = state == MARKER ? 8'hff : state == COUNT ? length : value;

    function automatic state_t emit_run(input logic [7:0] bytes, sample);
        return bytes >= 4 || sample == 8'hff ? MARKER : LITERALS;
    endfunction

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= COLLECT;
            length <= 0;
            final_run <= 0;
            saved_count <= 0;
        end else if (state == COLLECT) begin
            if (available) begin
                saved_count <= offered_count - used;
                saved_data <= used == 1 ? {8'd0, b} : offered;
                saved_last <= offered_last;
                if (accept_first) begin
                    value <= a;
                    length <= new_length;
                end
                if (!accept_first || new_length == 255 || last_consumed) begin
                    final_run <= last_consumed;
                    state <= emit_run(new_length, accept_first ? a : value);
                end
            end
        end else if (out_ready) begin
            case (state)
                MARKER: state <= COUNT;
                COUNT: state <= VALUE;
                default: if (final_byte) begin
                    length <= 0;
                    final_run <= 0;
                    state <= COLLECT;
                end else length <= length - 1'b1;
            endcase
        end
    end
endmodule
