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
    output logic commit_without_payload, fast_bit,
    output logic [15:0] range_state,
    output logic [63:0] low_state,
    output logic signed [7:0] count_state,
    output logic [3:0] flush_bytes,
    output logic [63:0] flush_word
);
    // Most uniform binary symbols retire on the acceptance edge.
    // Other symbols store interval and low displacement, normalize
    // in COMMIT and optionally deliver a spill via the RESULT state.
    typedef enum logic [1:0] {READY, COMMIT, FLUSH, RESULT} phase_t;
    phase_t phase;
    logic [15:0] raw_range;
    logic [16:0] displacement;
    logic [3:0] drop_q;

    // Preserve both separate product truncations before the subtraction.
    wire first = fl == 16'h8000;
    (* use_dsp = "yes" *) wire [17:0] prod_l = range_state[15:8] * fl[15:6];
    (* use_dsp = "yes" *) wire [17:0] prod_h = range_state[15:8] * fh[15:6];
    wire [6:0] corr_l = ({3'b0, max_symbol} - {3'b0, symbol} + 7'd1) << 2;
    wire [6:0] corr_h = ({3'b0, max_symbol} - {3'b0, symbol}) << 2;
    wire [16:0] upper = prod_l[17:1] + {10'b0, corr_l};
    wire [16:0] lower = prod_h[17:1] + {10'b0, corr_h};

    function automatic logic [1:0] lz4(input logic [3:0] x);
        lz4 = x[3] ? 2'd0 : x[2] ? 2'd1 : x[1] ? 2'd2 : 2'd3;
    endfunction
    wire [3:0] shift = |raw_range[15:12] ? {2'd0,lz4(raw_range[15:12])} :
                       |raw_range[11:8]  ? {2'd1,lz4(raw_range[11:8])} :
                       |raw_range[7:4]   ? {2'd2,lz4(raw_range[7:4])} :
                                          {2'd3,lz4(raw_range[3:0])};
    wire signed [7:0] accumulated = count_state + $signed({4'b0, shift});
    wire flush = accumulated >= 8'sd40;
    wire seven = accumulated >= 8'sd48;

    // Count starts at -9 and stays in [-9,39]. On a flush the sum is
    // 40..54, so subtract 48 or 56 to leave -8..-1. The unshifted split
    // is count+24 minus that same 48 or 56 and lies in [1,15].
    wire [3:0] drop = {count_state >= 8'sd32 && !seven, count_state[2:0]};
    // After normalizing, keep exactly new_count + 24 = 16..23 bits.
    wire [7:0] keep = (8'd1 << count_state[2:0]) - 8'd1;

    // For equiprobable binary symbols, the exact lower partition
    // is (range[15:8] << 7) + 4, including the minimum mass. The
    // other partition is its complement. Both normally need one
    // renormalization bit. The exceptional end buckets and potential
    // spills retain the full arithmetic path.
    wire [15:0] split = {1'b0, range_state[15:8], 7'd4};
    wire [15:0] other = range_state - split;
    wire binary_half = max_symbol == 1 && (symbol[0] ?
                       fl == 16'h4000 && fh == 0 :
                       fl == 16'h8000 && fh == 16'h4000);
    assign fast_bit = RETIRE_NO_FLUSH_AT_COMMIT && binary_half &&
                      (symbol[0] || (range_state[14:8] != 0 && !(&range_state[14:8]))) &&
                      count_state < 8'sd39;
    // READY and COMMIT use this 64-bit carry chain on disjoint cycles.
    wire [16:0] addend = phase == READY ? (symbol[0] ? {1'b0,other} : 17'd0) : displacement;
    wire [63:0] raw_low = low_state + {47'b0,addend};

    assign symbol_ready = phase == READY;
    assign result_valid = phase == RESULT;
    assign commit_without_payload = RETIRE_NO_FLUSH_AT_COMMIT && phase == COMMIT && !flush;

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= READY;
            range_state <= 16'h8000;
            low_state <= 0;
            count_state <= -8'sd9;
        end else begin
            case (phase)
                READY: if (symbol_valid) begin
                    raw_range <= first ? 16'(range_state - lower) : 16'(upper - lower);
                    displacement <= first ? 17'd0 : {1'b0, range_state} - upper;
                    if (fast_bit) begin
                        range_state <= symbol[0] ? {split[14:0],1'b0} : {other[14:0],1'b0};
                        low_state <= {raw_low[62:0],1'b0};
                        count_state <= count_state + 8'sd1;
                    end else phase <= COMMIT;
                end
                COMMIT: begin
                    range_state <= raw_range << shift;
                    low_state <= raw_low << shift;
                    count_state <= flush ? $signed({5'b11111, accumulated[2:0]}) : accumulated;
                    flush_bytes <= flush ? {3'd3, seven} : 4'd0;
                    flush_word <= flush ? raw_low : 64'd0;
                    drop_q <= drop;
                    if (flush) phase <= FLUSH;
                    else phase <= commit_without_payload && result_ready ? READY : RESULT;
                end
                FLUSH: begin
                    // Use the unshifted copy for the outgoing bytes. The
                    // retained suffix is already shifted, even across carry.
                    flush_word <= flush_word >> drop_q;
                    low_state <= {40'b0, low_state[23:16] & keep, low_state[15:0]};
                    phase <= RESULT;
                end
                RESULT: if (result_ready) phase <= READY;
                default: phase <= READY;
            endcase
        end
    end
endmodule
