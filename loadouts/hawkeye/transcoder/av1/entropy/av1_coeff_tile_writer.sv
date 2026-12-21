// Range-code square coefficient events into one tile-sized byte buffer.
module av1_coeff_tile_writer #(
    parameter int CAPACITY = 32768,
    localparam int ADDR_BITS = CAPACITY < 2 ? 1 : $clog2(CAPACITY)
) (
    input  logic clk, rst,
    input  logic tile_init_valid,
    output logic tile_init_ready,
    input  logic [7:0] tile_base_qindex,
    input  logic tile_enable_update,
    input  logic tile_finish_valid,
    output logic tile_finish_ready,
    input  logic in_valid,
    output logic in_ready,
    input  logic in_size32, in_chroma,
    input  logic [2:0] in_kind,
    input  logic [4:0] in_context,
    input  logic [3:0] in_value, in_alphabet,
    output logic out_valid,
    input  logic out_ready,
    output logic [7:0] out_byte,
    output logic out_last,
    output logic [ADDR_BITS:0] tile_length,
    output logic tile_error
);
    typedef enum logic [1:0] {IDLE, ACCEPT_EVENTS, DRAIN_TILE} stage_t;
    stage_t stage;
    logic cdf_init_ready, cdf_event_ready, cdf_token_valid;
    logic cdf_error, writer_error, writer_ready, finish;
    logic [15:0] icdf_before, icdf_after;
    logic [3:0] symbol_value, symbol_alphabet;

    assign tile_init_ready = stage == IDLE && cdf_init_ready && !writer_error;
    assign in_ready = stage == ACCEPT_EVENTS && cdf_event_ready && !writer_error;
    assign tile_finish_ready = stage == ACCEPT_EVENTS && !in_valid && cdf_init_ready && writer_ready && !tile_error;
    assign finish = tile_finish_valid && tile_finish_ready;
    assign tile_error = cdf_error || writer_error;

    av1_coeff_cdf cdf (
        .clk, .rst, .tile_init_valid(tile_init_valid && stage == IDLE && !writer_error),
        .tile_init_ready(cdf_init_ready), .tile_base_qindex, .tile_enable_update,
        .in_valid(in_valid && stage == ACCEPT_EVENTS && !writer_error), .in_ready(cdf_event_ready),
        .in_size32, .in_chroma, .in_kind, .in_context, .in_value, .in_alphabet,
        .out_valid(cdf_token_valid), .out_ready(writer_ready && !writer_error),
        .out_icdf_before(icdf_before), .out_icdf_after(icdf_after),
        .out_symbol(symbol_value), .out_alphabet(symbol_alphabet), .tile_error(cdf_error)
    );

    av1_tile_range_writer #(.CAPACITY(CAPACITY)) writer (
        .clk, .rst, .in_valid(cdf_token_valid || finish), .in_ready(writer_ready), .finish,
        .icdf_before, .icdf_after, .symbol_index(symbol_value), .alphabet_size({1'b0, symbol_alphabet}),
        .out_valid, .out_ready, .out_byte, .out_last, .tile_length, .error(writer_error)
    );

    always_ff @(posedge clk) begin
        if (rst) stage <= IDLE;
        else begin
            case (stage)
                IDLE: if (tile_init_valid && tile_init_ready) stage <= ACCEPT_EVENTS;
                ACCEPT_EVENTS: if (finish) stage <= DRAIN_TILE;
                DRAIN_TILE: if (out_valid && out_ready && out_last) stage <= IDLE;
                default: stage <= IDLE;
            endcase
        end
    end
endmodule
