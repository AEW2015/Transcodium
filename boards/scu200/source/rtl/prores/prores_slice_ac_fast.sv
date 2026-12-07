`timescale 1ns/1ps

// Byte-fed progressive AC scanner. Input starts at the byte containing
// the first AC bit and ends at the last byte of that slice plane.
module prores_slice_ac_fast (
    input logic clk, reset,
    input logic start_valid, empty,
    input logic [2:0] log2_blocks, prefix_skip,
    output logic start_ready,

    input logic in_valid, in_last,
    input logic [2:0] in_bytes,
    input logic [31:0] in_data,
    output logic in_ready,

    output logic coeff_valid,
    input logic coeff_ready,
    output logic [4:0] coeff_block,
    output logic [5:0] coeff_scan_index, coeff_raster_index,
    output logic [10:0] coeff_run,
    output logic signed [15:0] coeff_value,

    output logic status_valid,
    input logic status_ready,
    output logic [1:0] status
);
    localparam logic [0:63][5:0] PROGRESSIVE_SCAN = {
         6'd0,  6'd1,  6'd8,  6'd9,  6'd2,  6'd3, 6'd10, 6'd11,
        6'd16, 6'd17, 6'd24, 6'd25, 6'd18, 6'd19, 6'd26, 6'd27,
         6'd4,  6'd5, 6'd12, 6'd20, 6'd13,  6'd6,  6'd7, 6'd14,
        6'd21, 6'd28, 6'd29, 6'd22, 6'd15, 6'd23, 6'd30, 6'd31,
        6'd32, 6'd33, 6'd40, 6'd48, 6'd41, 6'd34, 6'd35, 6'd42,
        6'd49, 6'd56, 6'd57, 6'd50, 6'd43, 6'd36, 6'd37, 6'd44,
        6'd51, 6'd58, 6'd59, 6'd52, 6'd45, 6'd38, 6'd39, 6'd46,
        6'd53, 6'd60, 6'd61, 6'd54, 6'd47, 6'd55, 6'd62, 6'd63
    };
    localparam logic [0:15][7:0] RUN_BOOKS = {
        8'h06, 8'h06, 8'h05, 8'h05, 8'h04, 8'h29, 8'h29, 8'h29,
        8'h29, 8'h28, 8'h28, 8'h28, 8'h28, 8'h28, 8'h28, 8'h4c
    };
    localparam logic [0:9][7:0] LEVEL_BOOKS = {
        8'h04, 8'h0a, 8'h05, 8'h06, 8'h04, 8'h28, 8'h28, 8'h28,
        8'h28, 8'h4c
    };

    typedef enum logic [2:0] {IDLE, SKIP, RUN, LEVEL, FINISH, RESULT} state_t;
    state_t state;
    logic end_seen, coeff_pending;
    logic [2:0] skip_count, block_shift;
    logic [4:0] block_mask;
    logic [10:0] position, run_value;
    logic [7:0] run_book, level_book;
    logic [31:0] lookahead;
    logic [5:0] valid_bits, word_bits, pop_bits;
    logic [30:0] word_code;
    logic word_valid, invalid_word, push_ready, pop_valid, pop_ready;
    wire start_accept = start_valid && start_ready;
    wire active = state == SKIP || state == RUN || state == LEVEL;
    wire coeff_slot_free = !coeff_pending || coeff_ready;
    wire [7:0] codebook = state == LEVEL ? level_book : run_book;
    wire [31:0] new_position = 32'(position) + 32'(word_code) + 1;
    wire [11:0] position_limit = 12'd64 << block_shift;
    wire [15:0] magnitude = 16'(word_code) + 1;
    wire has_sign = word_bits < valid_bits;
    wire negative = lookahead[5'd31 - 5'(word_bits)];

    assign start_ready = state == IDLE;
    assign in_ready = active && !end_seen && push_ready;
    assign coeff_valid = coeff_pending;
    assign status_valid = state == RESULT;

    prores_bit_reservoir reservoir (
        .clk, .reset(reset || start_accept),
        .push_valid(in_valid && active && !end_seen),
        .push_data(in_data), .push_bytes(in_bytes), .push_ready,
        .pop_valid, .pop_bits, .pop_ready, .lookahead, .valid_bits
    );

    prores_word_peek peek (
        .lookahead, .valid_bits, .codebook, .word_valid, .invalid_word,
        .word_bits, .word_code, .small_code()
    );

    always_comb begin
        pop_bits = word_bits;
        pop_valid = 0;
        case (state)
            SKIP: begin
                pop_bits = 6'(skip_count);
                pop_valid = 1;
            end
            RUN: pop_valid = word_valid;
            LEVEL: begin
                pop_bits = word_bits + 1;
                pop_valid = word_valid && has_sign && coeff_slot_free;
            end
            default: ;
        endcase
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            coeff_pending <= 0;
            end_seen <= 0;
        end else begin
            if (in_valid && in_ready && in_last)
                end_seen <= 1;
            if (coeff_pending && coeff_ready)
                coeff_pending <= 0;
            case (state)
                IDLE: if (start_accept) begin
                    end_seen <= 0;
                    if (log2_blocks > 5 || empty) begin
                        status <= log2_blocks > 5 ? 1 : 0;
                        state <= RESULT;
                    end else begin
                        block_shift <= log2_blocks;
                        block_mask <= 5'((6'd1 << log2_blocks) - 1);
                        position <= 11'((6'd1 << log2_blocks) - 1);
                        skip_count <= prefix_skip;
                        run_book <= RUN_BOOKS[4];
                        level_book <= LEVEL_BOOKS[2];
                        state <= prefix_skip != 0 ? SKIP : RUN;
                    end
                end
                SKIP: begin
                    if (pop_ready)
                        state <= RUN;
                    else if (end_seen) begin
                        status <= 2;
                        state <= FINISH;
                    end
                end
                RUN: begin
                    if (word_valid) begin
                        if (new_position >= 32'(position_limit)) begin
                            status <= 3;
                            state <= FINISH;
                        end else begin
                            position <= 11'(new_position);
                            run_value <= 11'(word_code);
                            run_book <= RUN_BOOKS[word_code < 15 ? 4'(word_code) : 4'd15];
                            state <= LEVEL;
                        end
                    end else if (end_seen && valid_bits <= 7 && lookahead == 0) begin
                        status <= 0;
                        state <= FINISH;
                    end else if (invalid_word || end_seen) begin
                        status <= invalid_word ? 3 : 2;
                        state <= FINISH;
                    end
                end
                LEVEL: begin
                    if (word_valid && has_sign) begin
                        if (coeff_slot_free) begin
                            if (word_code >= 32768 || (!negative && magnitude == 16'h8000)) begin
                                status <= 3;
                                state <= FINISH;
                            end else begin
                                coeff_block <= 5'(position) & block_mask;
                                coeff_scan_index <= 6'(position >> block_shift);
                                coeff_raster_index <= PROGRESSIVE_SCAN[6'(position >> block_shift)];
                                coeff_run <= run_value;
                                coeff_value <= negative ? -$signed(magnitude) : $signed(magnitude);
                                coeff_pending <= 1;
                                level_book <= LEVEL_BOOKS[magnitude < 9 ? 4'(magnitude) : 4'd9];
                                state <= RUN;
                            end
                        end
                    end else if (invalid_word || end_seen) begin
                        status <= invalid_word ? 3 : 2;
                        state <= FINISH;
                    end
                end
                FINISH: if (coeff_slot_free)
                    state <= RESULT;
                RESULT: if (status_ready)
                    state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
