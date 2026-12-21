// One fixed-profile AV1 camera tile. Each leaf takes Y, Cb, then Cr events.
module av1_dc_camera_tile_writer #(
    parameter int CAPACITY = 32768,
    localparam int ADDR_BITS = CAPACITY < 2 ? 1 : $clog2(CAPACITY)
) (
    input  logic clk, rst,
    input  logic tile_init_valid,
    output logic tile_init_ready,
    input  logic tile_enable_update,
    output logic coeff_block_active,
    output logic [4:0] block_x,
    output logic [5:0] block_y,
    input  logic coeff_block_finish_valid,
    output logic coeff_block_finish_ready,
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
    typedef enum logic [2:0] {IDLE, START_MODE, WRITE_MODE, WRITE_COEFF, FINISH, DRAIN} state_t;
    state_t state;

    logic launch, mode_init_ready, mode_start_ready, mode_block_last, mode_block_done;
    logic mode_valid, coeff_init_ready, coeff_input_ready, coeff_valid, coeff_error;
    logic mode_output_ready, coeff_output_ready, writer_ready, writer_error, finish;
    logic [15:0] mode_before, mode_after, coeff_before, coeff_after;
    logic [3:0] mode_symbol, mode_alphabet, coeff_symbol, coeff_alphabet;

    assign tile_init_ready = !rst && state == IDLE && mode_init_ready && coeff_init_ready && !tile_error;
    assign launch = tile_init_valid && tile_init_ready;
    assign coeff_block_active = !rst && state == WRITE_COEFF && !tile_error;
    assign coeff_block_finish_ready = coeff_block_active && !in_valid && coeff_init_ready;
    assign in_ready = coeff_block_active && coeff_input_ready;
    assign mode_output_ready = state == WRITE_MODE && writer_ready && !tile_error;
    assign coeff_output_ready = coeff_block_active && writer_ready;
    assign finish = state == FINISH && writer_ready && !tile_error;
    assign tile_error = coeff_error || writer_error;

    av1_dc_mode_intervals mode_intervals (
        .clk, .rst,
        .tile_init_valid(launch), .tile_init_ready(mode_init_ready), .tile_enable_update,
        .block_start_valid(state == START_MODE && !tile_error), .block_start_ready(mode_start_ready),
        .block_x, .block_y, .block_last(mode_block_last), .block_done_valid(mode_block_done),
        .block_done_ready(coeff_block_finish_valid && coeff_block_finish_ready),
        .out_valid(mode_valid), .out_ready(mode_output_ready), .out_kind(), .out_context(),
        .out_symbol(mode_symbol), .out_alphabet(mode_alphabet),
        .out_icdf_before(mode_before), .out_icdf_after(mode_after)
    );

    av1_coeff_cdf coefficients (
        .clk, .rst,
        .tile_init_valid(launch), .tile_init_ready(coeff_init_ready), .tile_base_qindex(8'd120),
        .tile_enable_update, .in_valid(in_valid && coeff_block_active), .in_ready(coeff_input_ready),
        .in_size32, .in_chroma, .in_kind, .in_context, .in_value, .in_alphabet,
        .out_valid(coeff_valid), .out_ready(coeff_output_ready),
        .out_icdf_before(coeff_before), .out_icdf_after(coeff_after),
        .out_symbol(coeff_symbol), .out_alphabet(coeff_alphabet), .tile_error(coeff_error)
    );

    av1_tile_range_writer #(.CAPACITY(CAPACITY)) writer (
        .clk, .rst, .in_ready(writer_ready), .finish,
        .in_valid((state == WRITE_MODE && !tile_error && mode_valid) ||
                  (coeff_block_active && coeff_valid) || finish),
        .icdf_before(state == WRITE_MODE ? mode_before : coeff_before),
        .icdf_after(state == WRITE_MODE ? mode_after : coeff_after),
        .symbol_index(state == WRITE_MODE ? mode_symbol : coeff_symbol),
        .alphabet_size({1'b0, state == WRITE_MODE ? mode_alphabet : coeff_alphabet}),
        .out_valid, .out_ready, .out_byte, .out_last, .tile_length, .error(writer_error)
    );

    always_ff @(posedge clk) begin
        if (rst) state <= IDLE;
        else begin
            case (state)
                IDLE: if (launch) state <= START_MODE;
                START_MODE: if (mode_start_ready && !tile_error) state <= WRITE_MODE;
                WRITE_MODE: if (mode_block_done) state <= WRITE_COEFF;
                WRITE_COEFF: if (coeff_block_finish_valid && coeff_block_finish_ready)
                    state <= mode_block_last ? FINISH : START_MODE;
                FINISH: if (finish) state <= DRAIN;
                DRAIN: if (out_valid && out_ready && out_last) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
