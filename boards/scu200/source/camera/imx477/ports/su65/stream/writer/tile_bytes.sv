`timescale 1ns/1ps

// One-tile AV1 entropy stream. Keep the original parameters so that the
// staged tile hierarchy can still configure the arithmetic fast paths.
// Neither AW nor PACKED_ULTRARAM allocates storage in this writer.
module tile_bytes #(
    parameter int AW = 13,
    parameter bit PACKED_ULTRARAM = 0,
    parameter bit NO_FLUSH_FAST_PATH = 0,
    parameter bit RETIRE_NO_FLUSH_AT_COMMIT = 0
)(
    input logic clk, reset, start, submit, finish,
    input logic [15:0] fl, fh,
    input logic [3:0] symbol, max_symbol,
    output logic ready, done, error,
    output logic byte_valid, byte_last,
    output logic [7:0] byte_data,
    input logic byte_ready
);
    typedef enum logic [1:0] {IDLE, WAIT_RANGE, TAKE, APPEND} state_t;
    state_t state;
    logic clear_range, symbol_ready, result_valid, commit_without_payload;
    logic [15:0] range_state;
    logic [63:0] low_state, flush_word, chunk;
    logic signed [7:0] count_state;
    logic [3:0] flush_bytes, remaining;
    logic finishing, carry;

    // The last non-FF and a count of its trailing FFs are the only bytes
    // a later range carry can change. A leading FF can also be pending,
    // but carrying past the beginning of a tile is invalid.
    logic [7:0] pending;
    logic have_pending, repeating;
    logic [23:0] ff_count;

    wire [7:0] final_bits = count_state + 8'sd10;
    wire [3:0] final_bytes = 4'((final_bits + 8'd7) >> 3);
    wire signed [7:0] final_shift = count_state + 8'sd24 -
                                    $signed({1'b0, final_bytes, 3'b0});
    wire [63:0] endpoint = ((low_state + 64'h3fff) & ~64'h3fff) | 64'h4000;
    wire [63:0] final_chunk = endpoint >> final_shift[5:0];
    wire [63:0] payload = finishing ? final_chunk : flush_word;
    wire [3:0] bytes_to_write = finishing ? final_bytes : flush_bytes;
    wire [5:0] carry_bit = {bytes_to_write[2:0],3'b0};
    wire carry_in = bytes_to_write != 0 && payload[carry_bit];
    wire retire_without_take = state == WAIT_RANGE &&
        (commit_without_payload || (NO_FLUSH_FAST_PATH && result_valid && flush_bytes == 0));

    assign ready = !clear_range && state == IDLE && symbol_ready && !done && !error;
    assign clear_range = reset || start;

    entropy_step #(.RETIRE_NO_FLUSH_AT_COMMIT(RETIRE_NO_FLUSH_AT_COMMIT)) range_encoder (
        .clk, .reset(clear_range), .symbol_valid(submit && ready), .symbol_ready,
        .fl, .fh, .symbol, .max_symbol, .result_valid,
        .result_ready((state == TAKE && !finishing) || retire_without_take), .commit_without_payload,
        .range_state, .low_state, .count_state, .flush_bytes, .flush_word
    );

    // Keep the incoming byte in the chunk until all bytes it resolves
    // have transferred. After the last chunk, a zero count forces one
    // final drain, including any run of FF bytes at the end of the tile.
    wire [5:0] byte_shift = {remaining[2:0] - 3'd1,3'b0};
    wire [7:0] incoming = 8'(chunk >> byte_shift);
    wire drain = remaining == 0;
    wire extend_run = have_pending && !drain && !carry && incoming == 8'hff;
    assign byte_valid = !clear_range && state == APPEND && have_pending && !extend_run;
    assign byte_data = repeating ? {8{!carry}} : pending + 8'(carry);
    assign byte_last = byte_valid && drain && ff_count == 0;

    always_ff @(posedge clk) begin
        if (clear_range) begin
            state <= IDLE;
            done <= 0;
            error <= 0;
            finishing <= 0;
            carry <= 0;
            chunk <= 0;
            remaining <= 0;
            pending <= 0;
            have_pending <= 0;
            repeating <= 0;
            ff_count <= 0;
        end else begin
            case (state)
                IDLE: if (submit && ready) begin
                    if (fl > 16'h8000 || fh > fl || symbol > max_symbol)
                        error <= 1;
                    else state <= WAIT_RANGE;
                end else if (finish && ready) begin
                    finishing <= 1;
                    state <= TAKE;
                end
                WAIT_RANGE: if (retire_without_take) state <= IDLE;
                            else if (result_valid) state <= TAKE;
                TAKE: begin
                    chunk <= payload;
                    remaining <= bytes_to_write;
                    carry <= carry_in;
                    if (bytes_to_write == 0 && !finishing) state <= IDLE;
                    else if (bytes_to_write > 7 || (bytes_to_write == 0 && !have_pending) ||
                             (carry_in && (!have_pending || pending == 8'hff))) begin
                        state <= IDLE;
                        error <= 1;
                    end else state <= APPEND;
                end
                APPEND: if (!byte_valid || byte_ready) begin
                    if (byte_valid && ff_count != 0) begin
                        repeating <= 1;
                        ff_count <= ff_count - 1'b1;
                    end else if (drain) begin
                        done <= 1;
                        state <= IDLE;
                    end else begin
                        if (extend_run) ff_count <= ff_count + 1'b1;
                        else begin
                            pending <= incoming;
                            have_pending <= 1;
                        end
                        repeating <= 0;
                        carry <= 0;
                        remaining <= remaining - 1'b1;
                        if (remaining == 1 && !finishing) state <= IDLE;
                        if (extend_run && &ff_count) begin
                            state <= IDLE;
                            error <= 1;
                        end
                    end
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
