// DCT_DCT square scan and end-of-block metadata for the AV1 coefficient coder.
module av1_coeff_scan #(
    parameter int SIZE = 32
) (
    input  logic clk, rst,
    input  logic in_valid,
    output logic in_ready,
    input  logic [4:0] in_x, in_y,
    input  logic in_last,
    input  logic signed [20:0] in_level [0:3],
    output logic block_valid,
    input  logic block_ready,
    output logic [10:0] block_eob,
    output logic block_error,
    output logic coeff_valid,
    input  logic coeff_ready,
    output logic signed [20:0] coeff_level,
    output logic [9:0] coeff_index,
    output logic [4:0] coeff_x, coeff_y,
    output logic coeff_last
);
    localparam int LOG_SIZE = $clog2(SIZE);
    localparam int BANK_ADDR = 2 * LOG_SIZE - 2;
    localparam logic [4:0] EDGE = 5'(SIZE - 1);
    localparam logic [4:0] LAST_GROUP = 5'(SIZE - 4);

    function automatic logic [10*SIZE-1:0] diagonal_starts();
        for (int diagonal = 0; diagonal < SIZE; diagonal++)
            diagonal_starts[10*diagonal+:10] = 10'(diagonal * (diagonal + 1) / 2);
    endfunction
    localparam logic [10*SIZE-1:0] DIAGONAL_STARTS = diagonal_starts();

    typedef enum logic [2:0] {LOAD, EOB_COORDINATE, EOB_PREFIX, EOB_SUM, HEADER, COEFFICIENTS} state_t;
    state_t state;

    logic [4:0] load_x, load_y, last_x, last_y, candidate_x, candidate_y;
    logic nonzero, candidate_nonzero, proper_group;
    logic [10:0] eob;
    logic [5:0] last_diagonal;
    logic [LOG_SIZE-1:0] eob_prefix;
    logic [4:0] eob_offset;
    logic eob_falling;
    logic [9:0] eob_prefix_value;
    logic [4:0] previous_x, previous_y;
    logic [LOG_SIZE-3:0] read_x_group;
    logic [LOG_SIZE-1:0] read_y;
    logic read_enable;
    logic [BANK_ADDR-1:0] read_address, write_address;
    logic signed [20:0] read_level [0:3];

    function automatic logic [10:0] scan_key(input logic [4:0] x, y);
        logic [5:0] diagonal;
        diagonal = {1'b0, x} + {1'b0, y};
        return {diagonal, (diagonal[0] ? ~x : x)};
    endfunction

    function automatic logic [4:0] first_x(input logic [5:0] diagonal);
        return diagonal > {1'b0, EDGE} ? 5'(diagonal - {1'b0, EDGE}) : 5'd0;
    endfunction

    function automatic logic [4:0] final_x(input logic [5:0] diagonal);
        return diagonal > {1'b0, EDGE} ? EDGE : diagonal[4:0];
    endfunction

    assign last_diagonal = {1'b0, last_x} + {1'b0, last_y};

    always_comb begin : last_nonzero
        candidate_x = last_x;
        candidate_y = last_y;
        candidate_nonzero = nonzero;
        for (int lane = 0; lane < 4; lane++) begin
            if (in_level[lane] != 0 && (!candidate_nonzero ||
                scan_key(load_x + 5'(lane), load_y) > scan_key(candidate_x, candidate_y))) begin
                candidate_nonzero = 1'b1;
                candidate_x = load_x + 5'(lane);
                candidate_y = load_y;
            end
        end
    end

    always_comb begin : preceding_coefficient
        logic [5:0] diagonal, previous_diagonal;
        diagonal = {1'b0, coeff_x} + {1'b0, coeff_y};
        previous_diagonal = diagonal - 6'd1;
        if (diagonal[0] && coeff_x < final_x(diagonal)) begin
            previous_x = coeff_x + 5'd1;
            previous_y = coeff_y - 5'd1;
        end else if (!diagonal[0] && coeff_x > first_x(diagonal)) begin
            previous_x = coeff_x - 5'd1;
            previous_y = coeff_y + 5'd1;
        end else begin
            previous_x = previous_diagonal[0] ? first_x(previous_diagonal) : final_x(previous_diagonal);
            previous_y = 5'(previous_diagonal - {1'b0, previous_x});
        end
    end

    assign in_ready = state == LOAD && !rst;
    assign proper_group = {in_x, in_y} == {load_x, load_y} &&
                          in_last == ((load_x == LAST_GROUP) && (load_y == EDGE));
    assign block_valid = state == HEADER && !rst;
    assign block_eob = eob;
    assign coeff_valid = state == COEFFICIENTS && !rst;
    assign coeff_last = coeff_index == 0;
    assign coeff_level = read_level[coeff_x[1:0]];
    assign read_x_group = state == HEADER ? last_x[LOG_SIZE-1:2] : previous_x[LOG_SIZE-1:2];
    assign read_y = state == HEADER ? last_y[LOG_SIZE-1:0] : previous_y[LOG_SIZE-1:0];
    assign read_enable = (block_valid && block_ready && eob != 0) || (coeff_valid && coeff_ready && !coeff_last);
    assign read_address = {read_y, read_x_group};
    assign write_address = {load_y[LOG_SIZE-1:0], load_x[LOG_SIZE-1:2]};

    for (genvar lane = 0; lane < 4; lane++) begin : banks
        logic signed [20:0] levels [0:SIZE*SIZE/4-1];
        always_ff @(posedge clk) begin
            if (in_ready && in_valid && proper_group) levels[write_address] <= in_level[lane];
            if (read_enable) read_level[lane] <= levels[read_address];
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= LOAD;
            load_x <= '0;
            load_y <= '0;
            last_x <= '0;
            last_y <= '0;
            nonzero <= 1'b0;
        end else begin
            case (state)
                LOAD: if (in_valid) begin
                    last_x <= candidate_x;
                    last_y <= candidate_y;
                    nonzero <= candidate_nonzero;
                    if (!proper_group || in_last) begin
                        state <= proper_group && candidate_nonzero ? EOB_COORDINATE : HEADER;
                        load_x <= '0;
                        load_y <= '0;
                        nonzero <= 1'b0;
                        block_error <= !proper_group;
                        eob <= 0;
                    end else if (load_x == LAST_GROUP) begin
                        load_x <= '0;
                        load_y <= load_y + 5'd1;
                    end else begin
                        load_x <= load_x + 5'd4;
                    end
                end
                EOB_COORDINATE: begin
                    eob_falling <= last_diagonal > {1'b0, EDGE};
                    eob_prefix <= last_diagonal <= {1'b0, EDGE} ? LOG_SIZE'(last_diagonal) :
                                  LOG_SIZE'(6'(2 * SIZE - 1) - last_diagonal);
                    eob_offset <= last_diagonal[0] ? final_x(last_diagonal) - last_x : last_x - first_x(last_diagonal);
                    state <= EOB_PREFIX;
                end
                EOB_PREFIX: begin
                    eob_prefix_value <= DIAGONAL_STARTS[10*eob_prefix+:10];
                    state <= EOB_SUM;
                end
                EOB_SUM: begin
                    if (eob_falling) eob <= 11'(SIZE * SIZE + 1) + 11'(eob_offset) - 11'(eob_prefix_value);
                    else eob <= 11'(eob_prefix_value) + 11'(eob_offset) + 11'd1;
                    state <= HEADER;
                end
                HEADER: if (block_ready) begin
                    if (eob == 0) state <= LOAD;
                    else begin
                        coeff_index <= 10'(eob - 11'd1);
                        coeff_x <= last_x;
                        coeff_y <= last_y;
                        state <= COEFFICIENTS;
                    end
                end
                COEFFICIENTS: if (coeff_ready) begin
                    if (coeff_last) state <= LOAD;
                    else begin
                        coeff_index <= coeff_index - 10'd1;
                        coeff_x <= previous_x;
                        coeff_y <= previous_y;
                    end
                end
                default: state <= LOAD;
            endcase
        end
    end
endmodule
