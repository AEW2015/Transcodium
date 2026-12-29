`timescale 1ns/1ps
// AV2 v1.0.0 §8.2. Single arithmetic partition with streaming carry resolution.
// CDF edges are ascending Q15 values, excluding rate and activation count.
// prev = cdf[s - 1], ignored for s=0. cur = cdf[s], ignored for s=N-1.
// in_literal encodes in_symbol[0] as a bypass bit (read_bool).
// Hold input until accepted. Assert in_last WITH the last token. Abort/reset
// discards even stalled bytes. After error, discard this tile and assert abort.
module av2_range #(
    parameter integer RUN_BITS = 24,
    parameter bit FAST = 0,
    parameter bit COUNT_ONLY = 0
) (
    input  logic clk, rst,
    /* verilator lint_off SYMRSVDWORD */
    input  logic abort,
    /* verilator lint_on SYMRSVDWORD */
    input  logic in_valid,
    output logic in_ready,
    input  logic in_last, in_literal,
    input  logic [3:0] in_symbol,
    input  logic [4:0] in_nsyms,
    input  logic [14:0] in_cdf_prev, in_cdf_cur,
    output logic out_valid,
    input  logic out_ready,
    output logic out_first, out_last,
    output logic [7:0] out_data,
    output logic error,
    output logic [18:0] length
);
    // Prob_Inc[N-2][i] from the AV2 v1.0.0 prob_inc.h attachment, packed
    // with the increment for i=0 in the least significant nibble.
    function automatic logic [3:0] inc(input logic [4:0] n, input logic [2:0] i);
        logic [31:0] row;
        begin
            case (n)
                2: row = 32'h00000008;
                3: row = 32'h0000005a;
                4: row = 32'h0000048c;
                5: row = 32'h0000369c;
                6: row = 32'h000258ad;
                7: row = 32'h002469bd;
                8: row = 32'h02468ace;
                default: row = 0;
            endcase
            inc = row[i*4 +: 4];
        end
    endfunction

    function automatic logic [3:0] normalize(input logic [15:0] x);
        integer i;
        begin
            normalize = 15;
            for (i = 0; i < 16; i = i + 1)
                if (x[i]) normalize = 4'(15-i);
        end
    endfunction

    // In the high-throughput profile, compute the leading-zero count
    // directly after the interval subtraction. Parallel four-bit groups
    // keep this path independent of the larger low accumulator.
    function automatic logic [1:0] lz4(input logic [3:0] group_bits);
        lz4 = group_bits[3] ? 0 : group_bits[2] ? 1 : group_bits[1] ? 2 : 3;
    endfunction
    function automatic logic [3:0] fast_normalize(input logic [15:0] x);
        fast_normalize = |x[15:12] ? {2'd0,lz4(x[15:12])} :
                         |x[11:8]  ? {2'd1,lz4(x[11:8])} :
                         |x[7:4]   ? {2'd2,lz4(x[7:4])} : {2'd3,lz4(x[3:0])};
    endfunction

    typedef enum logic [3:0] {
        ACCEPT, SCALE, INTERVAL, NORM, SHIFT, CHECK, CARRY,
        EMIT, FILL, FINAL_BYTE, FAILED
    } state_t;
    state_t state;

    // At the lower Lattice clock, scale on acceptance and normalize
    // directly from the next interval. Keep both cost and byte paths aligned.
`ifdef LATTICE_RANGE2
    localparam bit TWO_CYCLE = FAST;
`else
    localparam bit TWO_CYCLE = 0;
`endif
    logic [15:0] width, raw_width;
    logic [35:0] low;
    logic [23:0] raw_low;
    logic [4:0] bits_pending;
    logic [3:0] shift_count;
    logic [11:0] pp_prev, pp_cur;
    (* use_dsp = "yes" *) logic [12:0] prod_prev, prod_cur;
    logic first_symbol, last_symbol, ending;

    // At symbol boundaries, 0..8 normalizations remain in low, plus
    // 15 fractional bits. One arithmetic step can add up to 12 bits.
    wire [7:0] inv_prev = 8'((-in_cdf_prev) >> 7);
    wire [7:0] inv_cur = 8'((-in_cdf_cur) >> 7);
    wire is_last = ({1'b0, in_symbol} + 5'd1 == in_nsyms);
    wire is_first = in_symbol == 0;
    wire [15:0] upper = first_symbol ? width : {prod_prev, 3'b0};
    wire [15:0] lower = last_symbol ? 16'b0 : {prod_cur, 3'b0};
    wire [15:0] interval_width = upper - lower;
    wire [15:0] displacement = width - upper;
    wire [3:0] direct_shift = fast_normalize(interval_width);
    wire [4:0] direct_count = bits_pending + {1'b0, direct_shift};
    wire [23:0] direct_low = low[23:0] + {8'b0, displacement};
    wire [4:0] new_count = bits_pending + {1'b0, shift_count};

    // Keep one extra bit for a carry into the previous byte. With at least
    // 9 bits pending, future increments to the retained interval (<65536)
    // cannot propagate more than one carry. Read at most two digits per step.
    wire [4:0] cut = bits_pending + 5'd7;
    wire [35:0] keep_mask = (36'b1 << cut) - 1'b1;
    // Smallest code point >= low with bit 14 set and lower bits zero.
    wire [8:0] rounded = 9'((low[23:0] + 24'h003fff) >> 15);
    wire [23:0] tail = {rounded, 1'b1, 14'b0};

    logic [8:0] digit;
    logic digit_last, held_valid, first;
    logic [7:0] held;
    logic [RUN_BITS-1:0] ff_count;

    // At CARRY and later, bits_pending already excludes the digit being
    // processed. Skip an idle CHECK unless a second digit or tail is due.
    wire immediate = FAST && !ending && bits_pending <= 8;
    state_t resume_state, after_byte;
    always_comb begin
        if (immediate) resume_state = ACCEPT;
        else resume_state = CHECK;
        if (digit_last) after_byte = FINAL_BYTE;
        else after_byte = resume_state;
    end

    assign error = state == FAILED;
    assign in_ready = state == ACCEPT && !rst && !abort;
    assign out_valid = (state == EMIT || state == FILL || state == FINAL_BYTE)
                       && !rst && !abort;
    assign out_first = out_valid && first;
    assign out_last = out_valid && state == FINAL_BYTE;
    assign out_data = state == EMIT ? held + {7'b0, digit[8]} :
                      state == FILL ? {8{!digit[8]}} : digit[7:0];

    // A frozen-CDF cost measurement needs only the normalized width.
    // One stop bit follows all shifts. No low, carry or output queue is
    // needed by the counter, which therefore cannot fall behind FAST.
    if (COUNT_ONLY) begin : measure
        logic [22:0] bits;
        always_ff @(posedge clk) begin
            if (rst || abort) bits <= 0;
            else if (in_valid && in_ready && in_literal) bits <= bits + 1'b1;
            else if (TWO_CYCLE && state == INTERVAL) bits <= bits + 23'(direct_shift);
            else if (state == SHIFT) bits <= bits + 23'(shift_count);
        end
        assign length = (bits[22] || &bits[21:3]) ? 19'h7ffff : bits[21:3] + 1'b1;
    end else assign length = 0;

    always_ff @(posedge clk) begin
        if (rst || abort || (state == FINAL_BYTE && out_ready)) begin
            state <= ACCEPT;
            low <= 0;
            width <= 16'h8000;
            bits_pending <= 0;
            ff_count <= 0;
            held_valid <= 0;
            first <= 1;
        end else begin
            case (state)
                ACCEPT: if (in_valid) begin
                    pp_prev <= {inv_prev, inc(in_nsyms, in_symbol[2:0] - 3'b1)};
                    pp_cur <= {inv_cur, inc(in_nsyms, in_symbol[2:0])};
                    first_symbol <= is_first;
                    last_symbol <= is_last;
                    ending <= in_last;
                    // Bypass does not change the normalized range. Fold its
                    // shift and optional add into one cycle for long escapes.
                    if (in_literal) begin
                        low <= {11'b0,low[23:0],1'b0} +
                               (in_symbol[0] ? {20'b0,width} : 36'b0);
                        bits_pending <= bits_pending + 1'b1;
                        state <= !COUNT_ONLY && (bits_pending == 8 || in_last) ? CHECK : ACCEPT;
                    end else if (in_nsyms < 2 || in_nsyms > 8 ||
                        {1'b0, in_symbol} >= in_nsyms ||
                        (!is_first && in_cdf_prev == 0) ||
                        (!is_last && in_cdf_cur == 0) ||
                        (!is_first && !is_last && in_cdf_prev > in_cdf_cur))
                        state <= FAILED;
                    else if (TWO_CYCLE) begin
                        prod_prev <= 13'((20'(width[15:8]) * {inv_prev, inc(in_nsyms, in_symbol[2:0] - 3'b1)}) >> 7);
                        prod_cur <= 13'((20'(width[15:8]) * {inv_cur, inc(in_nsyms, in_symbol[2:0])}) >> 7);
                        state <= INTERVAL;
                    end else state <= SCALE;
                end
                SCALE: begin
                    prod_prev <= 13'((20'(width[15:8]) * pp_prev) >> 7);
                    prod_cur <= 13'((20'(width[15:8]) * pp_cur) >> 7);
                    state <= INTERVAL;
                end
                INTERVAL: if (TWO_CYCLE) begin
                    low <= {12'b0, direct_low} << direct_shift;
                    width <= interval_width << direct_shift;
                    bits_pending <= direct_count;
                    if (interval_width == 0) state <= FAILED;
                    else state <= !COUNT_ONLY && (direct_count > 8 || ending) ? CHECK : ACCEPT;
                end else begin
                    raw_low <= low[23:0] + {8'b0, displacement};
                    raw_width <= interval_width;
                    if (FAST) begin
                        shift_count <= fast_normalize(interval_width);
                        state <= SHIFT;
                    end else state <= NORM;
                end
                NORM: begin
                    shift_count <= normalize(raw_width);
                    state <= raw_width == 0 ? FAILED : SHIFT;
                end
                SHIFT: begin
                    low <= {12'b0, raw_low} << shift_count;
                    width <= raw_width << shift_count;
                    bits_pending <= new_count;
                    if (FAST && raw_width == 0) state <= FAILED;
                    else state <= !COUNT_ONLY && (new_count > 8 || ending) ? CHECK : ACCEPT;
                end
                CHECK: begin
                    if (bits_pending > 8) begin
                        digit <= 9'(low >> cut);
                        digit_last <= 0;
                        bits_pending <= bits_pending - 5'd8;
                        low <= low & keep_mask;
                        state <= CARRY;
                    end else if (ending) begin
                        // Eight pending bits require a second byte (0x80).
                        digit <= 9'(tail >> cut);
                        digit_last <= bits_pending != 8;
                        bits_pending <= 0;
                        low <= 0;
                        state <= CARRY;
                    end else state <= ACCEPT;
                end
                CARRY: begin
                    if ((!held_valid || held == 8'hff) && digit[8])
                        state <= FAILED;
                    else if (!held_valid) begin
                        held <= digit[7:0];
                        held_valid <= 1;
                        state <= after_byte;
                    end else if (digit == 9'h0ff && !digit_last) begin
                        if (&ff_count) state <= FAILED;
                        else begin
                            ff_count <= ff_count + 1'b1;
                            state <= resume_state;
                        end
                    end else state <= EMIT;
                end
                EMIT: if (out_ready) begin
                    held <= digit[7:0];
                    first <= 0;
                    if (ff_count != 0) state <= FILL;
                    else state <= after_byte;
                end
                FILL: if (out_ready) begin
                    ff_count <= ff_count - 1'b1;
                    if (ff_count == 1) state <= after_byte;
                end
                FINAL_BYTE: state <= FINAL_BYTE;
                default: state <= FAILED;
            endcase
        end
    end
endmodule
