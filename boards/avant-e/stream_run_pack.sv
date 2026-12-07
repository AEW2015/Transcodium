// SPDX-License-Identifier: 0BSD

// Lossless wire format. Literal bytes other than FF stand alone. FF is
// followed by a nonzero run length and the repeated byte.
module stream_run_pack (
    input logic clk, reset,
    input logic in_valid, in_last,
    input logic [7:0] in_data,
    output logic in_ready,
    input logic out_ready,
    output logic out_valid, out_last,
    output logic [7:0] out_data
);
    typedef enum logic [2:0] {COLLECT, LITERALS, MARKER, LENGTH, VALUE} state_t;
    state_t state;
    logic [7:0] value, count, queued_value;
    logic final_run, queued, queued_last;

    assign in_ready = !reset && state == COLLECT;
    assign out_valid = !reset && state != COLLECT;
    assign out_last = out_valid && final_run && (state == VALUE || (state == LITERALS && count == 1));

    always_comb begin
        case (state)
            MARKER: out_data = 8'hff;
            LENGTH: out_data = count;
            default: out_data = value;
        endcase
    end

    function automatic state_t emit(input logic [7:0] bytes, sample);
        return bytes >= 4 || sample == 8'hff ? MARKER : LITERALS;
    endfunction

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= COLLECT;
            count <= 0;
            queued <= 0;
            final_run <= 0;
        end else if (state == COLLECT) begin
            if (in_valid) begin
                if (count == 0 || (in_data == value && count != 255)) begin
                    value <= in_data;
                    count <= count + 1'b1;
                    if (in_last) begin
                        final_run <= 1;
                        state <= emit(count + 1'b1, in_data);
                    end
                end else begin
                    queued <= 1;
                    queued_value <= in_data;
                    queued_last <= in_last;
                    state <= emit(count, value);
                end
            end
        end else if (out_ready) begin
            case (state)
                MARKER: state <= LENGTH;
                LENGTH: state <= VALUE;
                default: if (state == LITERALS && count != 1) begin
                    count <= count - 1'b1;
                end else if (queued) begin
                    count <= 1;
                    value <= queued_value;
                    final_run <= queued_last;
                    queued <= 0;
                    state <= queued_last ? emit(1, queued_value) : COLLECT;
                end else begin
                    count <= 0;
                    final_run <= 0;
                    state <= COLLECT;
                end
            endcase
        end
    end
endmodule
