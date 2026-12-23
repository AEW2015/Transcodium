`timescale 1ns/1ps

// Coefficient tokens for AV1 square 8x8 and 16x16 DCT_DCT blocks.
// The tile controller selects the CDF bank from token_kind, plane and
// transform size. It handles any transform-type token at the indicated gap.
module av1_dct_coeff_tokens #(
    parameter int N = 16,
    localparam int ROW_BITS = $clog2(N),
    localparam int COUNT = N*N,
    localparam int POS_BITS = 2*ROW_BITS
) (
    input logic clk, reset,
    input logic row_valid, chroma,
    output logic row_ready,
    input logic [18*N-1:0] row_levels,
    input logic [3:0] skip_context,
    input logic [1:0] dc_sign_context,
    output logic tx_type_gap,
    input logic tx_type_done,
    output logic token_valid,
    input logic token_ready,
    output logic [2:0] token_kind,
    output logic [4:0] token_context,
    output logic [3:0] token_symbol, token_max,
    output logic block_done
);
    localparam logic [2:0] SKIP_KIND=0, EOB_KIND=1, EOB_EXTRA_KIND=2,
        BASE_EOB_KIND=3, BASE_KIND=4, RANGE_KIND=5, DC_SIGN_KIND=6, BIT_KIND=7;
    typedef enum logic [3:0] {
        LOAD, EOB_DRAIN, SKIP, TX_TYPE, EOB, EOB_EXTRA, EOB_TAIL, BASE_ADDRESS, LEVEL_READ,
        LEVEL_CONTEXT, BASE, RANGE, SIGN_ADDRESS, SIGN, GOLOMB_ZERO,
        GOLOMB_VALUE
    } state_t;
    state_t state;

    function automatic logic [COUNT*POS_BITS-1:0] make_scan(input bit inverse, input int dim);
        logic [COUNT*POS_BITS-1:0] table_data;
        int position, row_index, column_index, offset, first_row, last_row;
        table_data = '0;
        position = 0;
        for (int diagonal = 0; diagonal < 2*dim-1; diagonal++) begin
            first_row = diagonal < dim ? 0 : diagonal-(dim-1);
            last_row = diagonal < dim ? diagonal : dim-1;
            for (int i = 0; i < dim; i++) if (i <= last_row-first_row) begin
                row_index = (diagonal & 1) != 0 ? first_row+i : last_row-i;
                column_index = diagonal-row_index;
                offset = row_index*N + column_index;
                if (inverse) table_data[offset*POS_BITS+:POS_BITS] = POS_BITS'(position);
                else table_data[position*POS_BITS+:POS_BITS] = POS_BITS'(offset);
                position++;
            end
        end
        return table_data;
    endfunction

    localparam logic [2047:0] SCAN = make_scan(0,16), INVERSE_SCAN = make_scan(1,16);
    localparam logic [2047:0] UV_SCAN = make_scan(0,8), UV_INVERSE = make_scan(1,8);
    // Reuse the cam5 row-parallel scan for both transform sizes. The
    // 8x8 scan still addresses a 16-wide raster, with explicit edge masks.
    wire [3:0] last = chroma ? 4'd7 : 4'd15;
    // Levels occupy the low 8x8 square. Diagonal eight can visit the
    // two unstored endpoints in the reverse luma scan. Chroma carries DC only.
    localparam int LANES = 8, WIDTH = 10, INDEX = 6;
    (* ram_style = "distributed" *) logic [WIDTH*LANES-1:0] level_rows [0:LANES-1];
    (* ram_style = "distributed" *) logic [4*LANES-1:0] capped_rows [0:LANES-1];
    wire [WIDTH*LANES-1:0] packed_row;
    for (genvar j=0; j<LANES; j++) assign packed_row[WIDTH*j+:WIDTH] = row_levels[18*j+:WIDTH];
    logic signed [17:0] level_q;
    logic [63:0] capped_input;
    logic [ROW_BITS-1:0] row_index;
    logic [INDEX:0] eob;
    logic row_end_valid;
    logic [POS_BITS-1:0] row_end_position, scan_index, raster_index;
    wire [4:0] lanes[16], pairs[8], fours[4], halves[2], last_nonzero;
    logic [3:0] context_levels[5];
    logic [3:0] saved_skip;
    logic [1:0] saved_dc_sign;
    logic [4:0] base_context, range_context;
    logic [17:0] magnitude, golomb_value;
    logic [3:0] range_remaining;
    logic negative;
    logic [1:0] range_step;
    logic [4:0] bit_index, zero_count;
    logic [INDEX:0] sign_entries;
    logic [WIDTH+1:0] sign_record;
    // Read the next raster address while the current BASE or RANGE is
    // being accepted. The first address is set up after the EOB prefix.
    wire [INDEX-1:0] lookup = INDEX'(state == BASE_ADDRESS ? scan_index : scan_index-1'b1);
    wire [7:0] scan_raster = chroma ? UV_SCAN[8*lookup+:8] : SCAN[8*lookup+:8];
    wire [7:0] row_scan = chroma ? UV_INVERSE[8*row_end_position+:8] :
                                  INVERSE_SCAN[8*row_end_position+:8];
    wire [INDEX:0] row_end = {1'b0,row_scan[INDEX-1:0]} + 1'b1;
    wire [ROW_BITS-1:0] raster_row = raster_index[POS_BITS-1:ROW_BITS];
    wire [ROW_BITS-1:0] raster_col = raster_index[ROW_BITS-1:0];
    wire eob_coeff = 9'(eob) == {1'b0,scan_index} + 1'b1;
    wire token_fire = token_valid && token_ready;
    assign row_ready = !reset && state == LOAD;
    assign tx_type_gap = !reset && state == TX_TYPE;
    wire advance_sign = token_fire && ((state == SIGN && sign_record[WIDTH+1:2] <= 14) ||
                                       (state == GOLOMB_VALUE && bit_index == 0));
    assign block_done = (state == SKIP && token_fire && eob == 0) ||
                        (advance_sign && sign_entries == 1);

    function automatic logic [17:0] absolute(input logic signed [17:0] value);
        return value[17] ? 18'(-value) : 18'(value);
    endfunction

    function automatic logic [4:0] log2_floor(input logic [17:0] value);
        logic [4:0] result;
        result = 0;
        for (int i = 0; i < 18; i++)
            if (value[i]) result = 5'(i);
        return result;
    endfunction

    function automatic logic [3:0] neighbor(input int row_delta, col_delta);
        int row_value, col_value;
        row_value = int'(raster_row) + row_delta;
        col_value = int'(raster_col) + col_delta;
        if (row_value >= LANES || col_value >= LANES ||
            row_value > int'(last) || col_value > int'(last)) return 0;
        return capped_rows[row_value][4*col_value+:4];
    endfunction

    function automatic logic [2:0] significance(input logic [3:0] value);
        return value > 3 ? 3'd3 : 3'(value);
    endfunction

    wire [17:0] eob_zero_based = 18'(eob) - 1'b1;
    wire [3:0] eob_symbol = eob == 1 ? 0 : 4'(log2_floor(eob_zero_based)+1'b1);
    wire [3:0] eob_extra_bits = eob <= 2 ? 0 : eob_symbol - 1'b1;
    wire [17:0] eob_extra = eob_zero_based - (18'd1 << eob_extra_bits);
    wire outside = int'(raster_row) >= LANES || int'(raster_col) >= LANES;
    wire [$clog2(LANES)-1:0] level_row = $clog2(LANES)'(raster_row);
    wire [$clog2(LANES)-1:0] level_col = $clog2(LANES)'(raster_col);
    wire signed [17:0] level = outside ? 18'sd0 :
        18'($signed(level_rows[level_row][WIDTH*int'(level_col)+:WIDTH]));
    wire [17:0] sign_magnitude = 18'(sign_record[WIDTH+1:2]);
    wire sign_negative = sign_record[1];
    wire sign_dc = sign_record[0];

    // BASE visits coefficients in reverse scan order. Stack nonzero
    // records only. Sign symbols then dequeue in forward order without
    // a second full scan, even for a sparse high-frequency block.
    (* ram_style = "distributed" *) logic [WIDTH+1:0] entries [0:(1<<INDEX)-1];
    wire push = state == BASE && token_fire && magnitude != 0;
    wire [INDEX-1:0] read_index = sign_entries[INDEX-1:0] - INDEX'(state == SIGN_ADDRESS ? 1 : 2);
    always_ff @(posedge clk) begin
        if (reset) sign_entries <= 0;
        else if (push) begin
            entries[sign_entries[INDEX-1:0]] <= {magnitude[WIDTH-1:0],negative,scan_index == 0};
            sign_entries <= sign_entries + 1'b1;
        end else if (advance_sign) sign_entries <= sign_entries - 1'b1;
        if (state == SIGN_ADDRESS || (advance_sign && sign_entries > 1))
            sign_record <= entries[read_index];
    end

    // The inverse scan index increases with column within each row.
    // Find the rightmost nonzero in a balanced tree and look up one index.
    for (genvar lane=0; lane<N; lane++) begin : columns
        wire [17:0] raw = row_levels[18*lane+:18];
        // Saturation depends on the sign extension and the low nibble.
        wire small_level = !raw[17] ? !(|raw[17:4]) : (&raw[17:4] && |raw[3:0]);
        wire [3:0] low = raw[17] ? -raw[3:0] : raw[3:0];
        assign capped_input[4*lane+:4] = small_level ? low : 4'd15;
        assign lanes[lane] = {(!chroma || lane < 8) && raw != 0,4'(lane)};
    end
    function automatic logic [4:0] rightmost(input logic [4:0] a, b);
        return b[4] ? b : a;
    endfunction
    for (genvar p=0; p<8; p++) assign pairs[p] = rightmost(lanes[2*p],lanes[2*p+1]);
    for (genvar p=0; p<4; p++) assign fours[p] = rightmost(pairs[2*p],pairs[2*p+1]);
    for (genvar p=0; p<2; p++) assign halves[p] = rightmost(fours[2*p],fours[2*p+1]);
    assign last_nonzero = rightmost(halves[0],halves[1]);

    always_ff @(posedge clk) begin
        if (reset) row_end_valid <= 0;
        else begin
            row_end_valid <= row_valid && row_ready && last_nonzero[ROW_BITS];
            if (row_valid && row_ready)
                row_end_position <= {row_index,last_nonzero[ROW_BITS-1:0]};
        end
    end

    always_ff @(posedge clk) if (row_valid && row_ready && int'(row_index) < LANES) begin
        level_rows[$clog2(LANES)'(row_index)] <= packed_row;
        capped_rows[$clog2(LANES)'(row_index)] <= capped_input[4*LANES-1:0];
    end

    always_comb begin
        token_valid = !reset;
        token_kind = BIT_KIND;
        token_context = 0;
        token_symbol = 0;
        token_max = 1;
        case (state)
            SKIP: begin
                token_kind = SKIP_KIND;
                token_context = 5'(saved_skip);
                token_symbol = 4'(eob == 0);
            end
            EOB: begin
                token_kind = EOB_KIND;
                token_symbol = eob_symbol;
                token_max = chroma ? 4'd6 : 4'd8;
            end
            EOB_EXTRA: begin
                token_kind = EOB_EXTRA_KIND;
                token_context = 5'(eob_symbol) - 5'd2;
                token_symbol = 4'(eob_extra[bit_index]);
            end
            EOB_TAIL: token_symbol = 4'(eob_extra[bit_index]);
            BASE: begin
                token_kind = eob_coeff ? BASE_EOB_KIND : BASE_KIND;
                token_context = base_context;
                token_symbol = (magnitude > 3 ? 4'd3 : 4'(magnitude)) - 4'(eob_coeff);
                token_max = eob_coeff ? 4'd2 : 4'd3;
            end
            RANGE: begin
                token_kind = RANGE_KIND;
                token_context = range_context;
                token_symbol = range_remaining > 3 ? 4'd3 : 4'(range_remaining);
                token_max = 3;
            end
            SIGN: begin
                token_kind = sign_dc ? DC_SIGN_KIND : BIT_KIND;
                token_context = sign_dc ? 5'(saved_dc_sign) : 5'd0;
                token_symbol = 4'(sign_negative);
            end
            GOLOMB_ZERO: token_symbol = 0;
            GOLOMB_VALUE: token_symbol = 4'(golomb_value[bit_index]);
            default: token_valid = 0;
        endcase
    end

    task automatic next_base;
        if (scan_index == 0) state <= SIGN_ADDRESS;
        else begin
            raster_index <= scan_raster;
            scan_index <= scan_index - 1'b1;
            state <= LEVEL_READ;
        end
    endtask

    task automatic next_sign;
        if (sign_entries == 1) begin
            state <= LOAD;
            eob <= 0;
        end else state <= SIGN;
    endtask

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= LOAD;
            row_index <= 0;
            eob <= 0;
        end else begin
            if (row_end_valid && row_end > eob) eob <= row_end;
            case (state)
                LOAD: if (row_valid && row_ready) begin
                    if (row_index == 0) begin
                        saved_skip <= skip_context;
                        saved_dc_sign <= dc_sign_context;
                    end
                    row_index <= row_index == last ? 0 : row_index+1'b1;
                    if (row_index == last) state <= EOB_DRAIN;
                end
                EOB_DRAIN: state <= SKIP;
                SKIP: if (token_fire) state <= eob == 0 ? LOAD : TX_TYPE;
                TX_TYPE: if (tx_type_done) state <= EOB;
                EOB: if (token_fire) begin
                    scan_index <= POS_BITS'(eob) - 1'b1;
                    bit_index <= 5'(eob_extra_bits) - 1'b1;
                    state <= eob_extra_bits != 0 ? EOB_EXTRA : BASE_ADDRESS;
                end
                EOB_EXTRA, EOB_TAIL: if (token_fire) begin
                    if (bit_index == 0) state <= BASE_ADDRESS;
                    else begin
                        bit_index <= bit_index - 1'b1;
                        state <= EOB_TAIL;
                    end
                end
                BASE_ADDRESS: begin
                    raster_index <= scan_raster;
                    state <= LEVEL_READ;
                end
                LEVEL_READ: begin
                    context_levels[0] <= neighbor(1,0);
                    context_levels[1] <= neighbor(0,1);
                    context_levels[2] <= neighbor(1,1);
                    context_levels[3] <= neighbor(2,0);
                    context_levels[4] <= neighbor(0,2);
                    level_q <= level;
                    state <= LEVEL_CONTEXT;
                end
                LEVEL_CONTEXT: begin
                    logic [3:0] sig;
                    logic [4:0] mag, base_offset, range_offset;
                    logic [ROW_BITS:0] diagonal;
                    magnitude <= absolute(level_q);
                    negative <= level_q[17];
                    sig = 4'((5'(significance(context_levels[0])) + 5'(significance(context_levels[1])) +
                              5'(significance(context_levels[2])) + 5'(significance(context_levels[3])) +
                              5'(significance(context_levels[4])) + 1'b1) >> 1);
                    mag = 5'((6'(context_levels[0]) + 6'(context_levels[1]) + 6'(context_levels[2]) + 1'b1) >> 1);
                    diagonal = {1'b0,raster_row} + {1'b0,raster_col};
                    base_offset = diagonal < 2 ? 1 : diagonal < 4 ? 6 : 21;
                    range_offset = raster_row < 2 && raster_col < 2 ? 7 : 14;
                    if (eob_coeff)
                        base_context <= scan_index == 0 ? 0 : scan_index <= (chroma ? 8'd8 : 8'd32) ? 1 :
                                        scan_index <= (chroma ? 8'd16 : 8'd64) ? 2 : 3;
                    else
                        base_context <= raster_index == 0 ? 0 : base_offset + (sig > 4 ? 5'd4 : {1'b0,sig});
                    range_context <= (raster_index == 0 ? 5'd0 : range_offset) + (mag > 6 ? 5'd6 : mag);
                    state <= BASE;
                end
                BASE: if (token_fire) begin
                    if (magnitude > 2) begin
                        // At most four range symbols precede the Golomb tail.
                        range_remaining <= magnitude >= 15 ? 4'd12 : magnitude[3:0] - 4'd3;
                        range_step <= 0;
                        state <= RANGE;
                    end else next_base();
                end
                RANGE: if (token_fire) begin
                    if (range_step == 3 || range_remaining < 3) next_base();
                    else begin
                        range_step <= range_step + 1'b1;
                        range_remaining <= range_remaining - 4'd3;
                    end
                end
                SIGN_ADDRESS: state <= SIGN;
                SIGN: if (token_fire) begin
                    if (sign_magnitude <= 14) next_sign();
                    else begin
                        logic [17:0] tail;
                        logic [4:0] highest;
                        tail = sign_magnitude - 18'd14;
                        highest = log2_floor(tail);
                        golomb_value <= tail;
                        bit_index <= highest;
                        zero_count <= highest;
                        state <= highest == 0 ? GOLOMB_VALUE : GOLOMB_ZERO;
                    end
                end
                GOLOMB_ZERO: if (token_fire) begin
                    zero_count <= zero_count - 1'b1;
                    if (zero_count == 1) state <= GOLOMB_VALUE;
                end
                GOLOMB_VALUE: if (token_fire) begin
                    if (bit_index == 0) next_sign();
                    else bit_index <= bit_index - 1'b1;
                end
                default: state <= LOAD;
            endcase
        end
    end
endmodule
