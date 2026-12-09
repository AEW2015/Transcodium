`timescale 1ns/1ps

// State update from libaom's od_ec_encode_cdf_q15 plus renormalization.
// The caller supplies CDF boundaries and handles byte carry, termination,
// tile framing, and updates to the named CDF.
module entropy_step #(
    parameter bit RETIRE_NO_FLUSH_AT_COMMIT = 0
) (
    input logic clk, reset, symbol_valid,
    output logic symbol_ready,
    input logic [15:0] fl, fh,
    input logic [3:0] symbol, max_symbol,
    output logic result_valid,
    input logic result_ready,
    output logic commit_without_payload,
    output logic [15:0] range_state,
    output logic [63:0] low_state,
    output logic signed [7:0] count_state,
    output logic [3:0] flush_bytes,
    output logic [63:0] flush_word
);
    typedef enum logic [2:0] { READY, UPDATE, NORMALIZE, COMMIT, RESULT } phase_t;
    phase_t phase;
    logic first;
    (* use_dsp = "yes" *) logic [17:0] prod_l, prod_h;
    logic [6:0] corr_l, corr_h;
    logic [15:0] raw_range;
    logic [63:0] raw_low, masked_low;
    logic [3:0] shift_q;
    logic signed [7:0] count_q;

    wire [16:0] upper = prod_l[17:1] + {10'b0, corr_l};
    wire [16:0] lower = prod_h[17:1] + {10'b0, corr_h};
    wire [16:0] subtract = {1'b0, range_state} - upper;
    wire [3:0] shift = leading_zeroes(raw_range);
    wire signed [7:0] accumulated = count_state + $signed({4'b0, shift});
    wire flush = accumulated >= 40;
    wire [3:0] num_bytes = 4'(accumulated >>> 3) + 1'b1;
    wire signed [7:0] drop = count_state + 8'sd24 - $signed({1'b0, num_bytes, 3'b0});
    wire [63:0] mask = (64'd1 << drop[5:0]) - 1'b1;

    function automatic logic [3:0] leading_zeroes(input logic [15:0] value);
        leading_zeroes = 15;
        for (int i = 0; i < 16; ++i)
            if (value[i]) leading_zeroes = 4'(15-i);
    endfunction

    assign symbol_ready = phase == READY;
    assign result_valid = phase == RESULT;
    // The arithmetic state is committed on this edge. Only the no-payload
    // control handshake can retire early; the registered result stays in RESULT.
    assign commit_without_payload = RETIRE_NO_FLUSH_AT_COMMIT && phase == COMMIT && flush_bytes == 0;

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= READY;
            range_state <= 16'h8000;
            low_state <= 0;
            count_state <= -8'sd9;
        end else begin
            case (phase)
                READY: if (symbol_valid) begin
                    prod_l <= range_state[15:8] * fl[15:6];
                    prod_h <= range_state[15:8] * fh[15:6];
                    first <= fl == 16'h8000;
                    corr_l <= ({3'b0, max_symbol} - {3'b0, symbol} + 7'd1) << 2;
                    corr_h <= ({3'b0, max_symbol} - {3'b0, symbol}) << 2;
                    phase <= UPDATE;
                end
                UPDATE: begin
                    raw_range <= first ? 16'(range_state - lower) : 16'(upper - lower);
                    raw_low <= first ? low_state : low_state + {47'b0, subtract};
                    phase <= NORMALIZE;
                end
                NORMALIZE: begin
                    shift_q <= shift;
                    count_q <= flush ? drop + $signed({4'b0, shift}) - 8'sd24 : accumulated;
                    masked_low <= flush ? raw_low & mask : raw_low;
                    flush_bytes <= flush ? num_bytes : 0;
                    flush_word <= flush ? raw_low >> drop[5:0] : 0;
                    phase <= COMMIT;
                end
                COMMIT: begin
                    low_state <= masked_low << shift_q;
                    range_state <= raw_range << shift_q;
                    count_state <= count_q;
                    phase <= commit_without_payload && result_ready ? READY : RESULT;
                end
                RESULT: if (result_ready) phase <= READY;
                default: phase <= READY;
            endcase
        end
    end
endmodule
