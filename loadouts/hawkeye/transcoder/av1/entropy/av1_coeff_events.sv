// Coefficient entropy events for a square AV1 DCT_DCT transform block.
module av1_coeff_events #(
    parameter int SIZE = 32
) (
    input  logic clk, rst,
    input  logic block_valid,
    output logic block_ready,
    input  logic [10:0] block_eob,
    input  logic block_error, block_chroma,
    input  logic [1:0] block_dc_sign_context,
    input  logic coeff_valid,
    output logic coeff_ready,
    input  logic signed [20:0] coeff_level,
    input  logic [9:0] coeff_index,
    input  logic [4:0] coeff_x, coeff_y,
    input  logic coeff_last,
    output logic symbol_valid,
    input  logic symbol_ready,
    output logic [2:0] symbol_kind,
    output logic [4:0] symbol_context,
    output logic [3:0] symbol_value, symbol_alphabet,
    output logic symbol_chroma,
    output logic done_valid,
    input  logic done_ready,
    output logic done_error
);
    localparam int LOG_SIZE = $clog2(SIZE);
    localparam int ADDR_BITS = 2 * LOG_SIZE;
    localparam logic [4:0] EDGE = 5'(SIZE - 1);
    localparam logic [2:0] EOB_FLAG = 3'd0, EOB_EXTRA = 3'd1, BASE_EOB = 3'd2,
        BASE = 3'd3, BASE_RANGE = 3'd4, DC_SIGN = 3'd5, BYPASS = 3'd6;
    typedef enum logic [3:0] {IDLE, EOB, READ_COEFF, EMIT_BASE, EMIT_RANGE,
        READ_SIGN, EMIT_SIGN, GOLOMB_ZERO, GOLOMB_DATA, DISCARD, DONE} stage_t;
    stage_t stage;

    logic eob_input_ready, eob_valid, eob_last;
    logic [1:0] eob_kind;
    logic [3:0] eob_value, eob_alphabet, eob_context;
    logic [1:0] dc_sign_context;
    logic good_header, good_coeff, coordinates_valid, first_coeff, take_coeff, symbol_fire;
    logic at_eob, end_range, finish_reverse_coeff;
    logic [10:0] remaining, eob_key;
    logic [4:0] expected_x, expected_y, current_x, current_y;
    logic [9:0] current_index;
    logic [20:0] input_magnitude, current_magnitude, sign_magnitude;
    logic [4:0] base_context, range_context, saved_range_context;
    logic [1:0] base_value, range_round;
    logic range_present;
    logic [3:0] range_residual, remaining_range;

    logic [ADDR_BITS-1:0] write_address;
    logic [5:0] neighbor_x [0:4], neighbor_y [0:4];
    logic [3:0] sample_read [0:4], neighbors [0:4];
    logic [4:0] sample_valid;

    logic [21:0] signs [0:SIZE*SIZE-1];
    logic [10:0] sign_count;
    logic [ADDR_BITS-1:0] sign_pointer;
    logic [21:0] sign_entry;
    logic [19:0] golomb_code;
    logic [4:0] golomb_high, golomb_position, golomb_zeros;

    function automatic logic [20:0] magnitude(input logic signed [20:0] level);
        return level[20] ? (~$unsigned(level) + 21'd1) : $unsigned(level);
    endfunction

    function automatic logic [10:0] scan_key(input logic [4:0] x, y);
        logic [5:0] diagonal;
        diagonal = {1'b0, x} + {1'b0, y};
        return {diagonal, diagonal[0] ? y : ~y};
    endfunction

    function automatic logic [4:0] low_axis(input logic [5:0] diagonal);
        return diagonal > {1'b0, EDGE} ? 5'(diagonal - {1'b0, EDGE}) : 5'd0;
    endfunction

    function automatic logic [4:0] high_axis(input logic [5:0] diagonal);
        return diagonal > {1'b0, EDGE} ? EDGE : diagonal[4:0];
    endfunction

    function automatic logic [9:0] previous_position(input logic [4:0] x, y);
        logic [5:0] diagonal, prior_diagonal;
        logic [4:0] prior_y;
        diagonal = {1'b0, x} + {1'b0, y};
        prior_diagonal = diagonal - 6'd1;
        if (diagonal[0] && y > low_axis(diagonal)) return {x + 5'd1, y - 5'd1};
        if (!diagonal[0] && y < high_axis(diagonal)) return {x - 5'd1, y + 5'd1};
        prior_y = prior_diagonal[0] ? high_axis(prior_diagonal) : low_axis(prior_diagonal);
        return {5'(prior_diagonal - {1'b0, prior_y}), prior_y};
    endfunction

    assign block_ready = stage == IDLE && eob_input_ready && !rst;
    assign good_header = !block_error && block_eob <= 11'(SIZE * SIZE) && block_dc_sign_context != 3;
    assign done_valid = stage == DONE && !rst;
    assign symbol_fire = symbol_valid && symbol_ready;
    assign end_range = remaining_range < 3 || range_round == 3;
    assign finish_reverse_coeff = symbol_fire &&
        ((stage == EMIT_BASE && !range_present) || (stage == EMIT_RANGE && end_range));
    assign coeff_ready = !rst && (stage == READ_COEFF || stage == DISCARD ||
        (remaining != 0 && finish_reverse_coeff));
    assign take_coeff = coeff_ready && coeff_valid;
    if (SIZE == 32) begin : full_coordinates
        assign coordinates_valid = 1'b1;
    end else begin : limited_coordinates
        assign coordinates_valid = coeff_x <= EDGE && coeff_y <= EDGE;
    end
    assign good_coeff = coordinates_valid &&
        coeff_index == 10'(remaining - 11'd1) && coeff_last == (remaining == 1) &&
        (first_coeff ? coeff_level != 0 : {coeff_x, coeff_y} == {expected_x, expected_y}) &&
        (!coeff_last || (coeff_x == 0 && coeff_y == 0));
    assign input_magnitude = magnitude(coeff_level);
    assign write_address = {coeff_y[LOG_SIZE-1:0], coeff_x[LOG_SIZE-1:0]};

    av1_eob_symbols #(.SIZE(SIZE)) eob_symbols (
        .clk, .rst, .in_valid(block_ready && block_valid && good_header && block_eob != 0),
        .in_ready(eob_input_ready), .in_eob(block_eob), .in_chroma(block_chroma),
        .symbol_valid(eob_valid), .symbol_ready(stage == EOB && symbol_ready),
        .symbol_kind(eob_kind), .symbol_value(eob_value), .symbol_alphabet(eob_alphabet),
        .symbol_context(eob_context), .symbol_chroma(), .symbol_last(eob_last)
    );

    av1_coeff_context #(.SIZE(SIZE)) coefficient_context (
        .x(current_x), .y(current_y), .scan_index(current_index), .at_eob, .magnitude(current_magnitude),
        .right(neighbors[0]), .below(neighbors[1]), .below_right(neighbors[2]),
        .right_two(neighbors[3]), .below_two(neighbors[4]), .base_context, .range_context,
        .base_symbol(base_value), .range_present, .range_residual, .golomb_present(), .golomb_value()
    );

    // The stencil needs five read ports. Mirroring preserves single-read RAM
    // inference on Arria. Every in-range neighbor precedes the current reverse
    // scan transfer, so an EOB bound excludes stale data without clearing RAM.
    for (genvar tap = 0; tap < 5; tap++) begin : context_memory
        localparam logic [5:0] DX = tap == 0 || tap == 2 ? 6'd1 : tap == 3 ? 6'd2 : 6'd0;
        localparam logic [5:0] DY = tap == 1 || tap == 2 ? 6'd1 : tap == 4 ? 6'd2 : 6'd0;
        logic [3:0] magnitudes [0:SIZE*SIZE-1];
        logic [ADDR_BITS-1:0] read_address;

        assign neighbor_x[tap] = {1'b0, coeff_x} + DX;
        assign neighbor_y[tap] = {1'b0, coeff_y} + DY;
        assign read_address = {neighbor_y[tap][LOG_SIZE-1:0], neighbor_x[tap][LOG_SIZE-1:0]};
        assign neighbors[tap] = sample_valid[tap] ? sample_read[tap] : 4'd0;

        always_ff @(posedge clk) begin
            if (take_coeff && good_coeff && stage != DISCARD) begin
                magnitudes[write_address] <= input_magnitude > 15 ? 4'd15 : input_magnitude[3:0];
                sample_read[tap] <= magnitudes[read_address];
                sample_valid[tap] <= !first_coeff && neighbor_x[tap] <= {1'b0, EDGE} &&
                    neighbor_y[tap] <= {1'b0, EDGE} &&
                    scan_key(neighbor_x[tap][4:0], neighbor_y[tap][4:0]) <= eob_key;
            end
        end
    end

    // Push just nonzero signed levels in reverse order. Popping gives the
    // forward sign/Golomb pass without revisiting zero coefficients.
    always_ff @(posedge clk) begin
        if (take_coeff && good_coeff && stage != DISCARD && coeff_level != 0)
            signs[sign_count[ADDR_BITS-1:0]] <= {coeff_last, coeff_level};
        if (stage == READ_SIGN) sign_entry <= signs[sign_pointer];
    end

    assign sign_magnitude = magnitude($signed(sign_entry[20:0]));
    assign golomb_code = 20'(sign_magnitude - 21'd14);
    always_comb begin
        golomb_high = '0;
        for (int bit_index = 1; bit_index < 20; bit_index++) begin
            if (golomb_code[bit_index]) golomb_high = 5'(bit_index);
        end
    end

    always_comb begin
        symbol_valid = !rst;
        symbol_kind = BYPASS;
        symbol_context = 5'd0;
        symbol_value = 4'd0;
        symbol_alphabet = 4'd2;
        case (stage)
            EOB: begin
                symbol_valid = eob_valid && !rst;
                case (eob_kind)
                    2'd0: symbol_kind = EOB_FLAG;
                    2'd1: symbol_kind = EOB_EXTRA;
                    default: symbol_kind = BYPASS;
                endcase
                symbol_context = {1'b0, eob_context};
                symbol_value = eob_value;
                symbol_alphabet = eob_alphabet;
            end
            EMIT_BASE: begin
                symbol_kind = at_eob ? BASE_EOB : BASE;
                symbol_context = base_context;
                symbol_value = {2'b0, base_value};
                symbol_alphabet = at_eob ? 4'd3 : 4'd4;
            end
            EMIT_RANGE: begin
                symbol_kind = BASE_RANGE;
                symbol_context = saved_range_context;
                symbol_value = remaining_range > 3 ? 4'd3 : remaining_range;
                symbol_alphabet = 4'd4;
            end
            EMIT_SIGN: begin
                symbol_kind = sign_entry[21] ? DC_SIGN : BYPASS;
                symbol_context = sign_entry[21] ? {3'b0, dc_sign_context} : 5'd0;
                symbol_value = {3'b0, sign_entry[20]};
            end
            GOLOMB_ZERO: symbol_value = 4'd0;
            GOLOMB_DATA: symbol_value = {3'b0, golomb_code[golomb_position]};
            default: symbol_valid = 1'b0;
        endcase
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            stage <= IDLE;
        end else begin
            case (stage)
                IDLE: if (block_ready && block_valid) begin
                    remaining <= block_eob;
                    first_coeff <= 1'b1;
                    sign_count <= '0;
                    symbol_chroma <= block_chroma;
                    dc_sign_context <= block_dc_sign_context;
                    done_error <= !good_header;
                    stage <= !good_header || block_eob == 0 ? DONE : EOB;
                end
                EOB: if (symbol_fire && eob_last) stage <= READ_COEFF;
                EMIT_BASE: if (symbol_fire && range_present) begin
                    saved_range_context <= range_context;
                    remaining_range <= range_residual;
                    range_round <= '0;
                    stage <= EMIT_RANGE;
                end
                EMIT_RANGE: if (symbol_fire && !end_range) begin
                    remaining_range <= remaining_range - 4'd3;
                    range_round <= range_round + 2'd1;
                end
                READ_SIGN: stage <= EMIT_SIGN;
                EMIT_SIGN: if (symbol_fire && sign_magnitude > 14) begin
                    golomb_position <= golomb_high;
                    golomb_zeros <= golomb_high;
                    stage <= golomb_high == 0 ? GOLOMB_DATA : GOLOMB_ZERO;
                end
                GOLOMB_ZERO: if (symbol_fire) begin
                    golomb_zeros <= golomb_zeros - 5'd1;
                    if (golomb_zeros == 1) stage <= GOLOMB_DATA;
                end
                GOLOMB_DATA: if (symbol_fire && golomb_position != 0)
                    golomb_position <= golomb_position - 5'd1;
                DONE: if (done_ready) stage <= IDLE;
                default: ;
            endcase

            if (finish_reverse_coeff) begin
                if (remaining != 0) stage <= READ_COEFF;
                else begin
                    sign_pointer <= ADDR_BITS'(sign_count - 11'd1);
                    stage <= READ_SIGN;
                end
            end
            if (take_coeff) begin
                remaining <= remaining - 11'd1;
                if (!good_coeff || stage == DISCARD) begin
                    done_error <= 1'b1;
                    stage <= coeff_last || remaining == 1 ? DONE : DISCARD;
                end else begin
                    if (first_coeff) eob_key <= scan_key(coeff_x, coeff_y);
                    first_coeff <= 1'b0;
                    at_eob <= first_coeff;
                    {expected_x, expected_y} <= previous_position(coeff_x, coeff_y);
                    current_x <= coeff_x;
                    current_y <= coeff_y;
                    current_index <= coeff_index;
                    current_magnitude <= input_magnitude;
                    if (coeff_level != 0) sign_count <= sign_count + 11'd1;
                    stage <= EMIT_BASE;
                end
            end
            if (symbol_fire && ((stage == EMIT_SIGN && sign_magnitude <= 14) ||
                                (stage == GOLOMB_DATA && golomb_position == 0))) begin
                sign_pointer <= sign_pointer - 1'b1;
                stage <= sign_pointer == 0 ? DONE : READ_SIGN;
            end
        end
    end
endmodule
