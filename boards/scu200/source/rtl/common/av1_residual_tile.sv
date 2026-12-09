`timescale 1ns/1ps

// Routes the square-DCT coefficient syntax to one adaptive tile coder.
// The initialization ROM is generated once for the chosen quantizer class.
module av1_residual_tile #(
    parameter string CDF_FILE = "",
    parameter int BYTE_ADDRESS_WIDTH = 13,
    parameter bit PACKED_ULTRARAM = 0,
    parameter bit NO_FLUSH_FAST_PATH = 0,
    parameter bit RETIRE_NO_FLUSH_AT_COMMIT = 0,
    parameter bit MODE_SYNTAX = 0,
    localparam int CDF_COUNT = MODE_SYNTAX ? 544 : 512,
    localparam int CDF_ADDR = $clog2(CDF_COUNT)
) (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic token_valid,
    output logic token_ready,
    input logic chroma,
    input logic [2:0] token_kind,
    input logic [4:0] token_context,
    input logic [3:0] token_symbol, token_max,
    input logic mode_valid,
    output logic mode_ready,
    input logic [9:0] mode_address,
    input logic [3:0] mode_symbol, mode_max,
    input logic finish,
    output logic finish_ready,
    output logic done, error,
    input logic [BYTE_ADDRESS_WIDTH-1:0] read_address,
    output logic [7:0] read_data,
    output logic [BYTE_ADDRESS_WIDTH:0] size
);
    typedef enum logic [1:0] {IDLE, INITIALIZE, START, CODING} state_t;
    state_t state;
    logic [CDF_ADDR-1:0] seed_address;
    logic [255:0] seed [CDF_COUNT];
    logic seed_ready, lane_ready, lane_finish_ready;
    wire using_mode = MODE_SYNTAX && mode_valid;
    wire [CDF_ADDR-1:0] address = using_mode ? CDF_ADDR'(mode_address) :
                                     CDF_ADDR'({chroma,token_kind,token_context});
    initial if (CDF_FILE != "") $readmemh(CDF_FILE, seed);

    assign start_ready = !reset && state == IDLE;
    assign token_ready = state == CODING && lane_ready && !using_mode;
    assign mode_ready = MODE_SYNTAX && state == CODING && lane_ready;
    assign finish_ready = state == CODING && lane_finish_ready;

    av1_adaptive_tile #(
        .CONTEXT_ADDRESS_WIDTH(CDF_ADDR), .BYTE_ADDRESS_WIDTH(BYTE_ADDRESS_WIDTH),
        .PACKED_ULTRARAM(PACKED_ULTRARAM), .NO_FLUSH_FAST_PATH(NO_FLUSH_FAST_PATH),
        .RETIRE_NO_FLUSH_AT_COMMIT(RETIRE_NO_FLUSH_AT_COMMIT)
    ) lane (
        .clk, .reset, .load_valid(state == INITIALIZE), .load_ready(seed_ready),
        .load_address(seed_address), .load_cdf(seed[seed_address]), .start(state == START),
        .in_valid((token_valid || using_mode) && state == CODING), .in_ready(lane_ready),
        .in_address(address), .in_symbol(using_mode ? mode_symbol : token_symbol),
        .in_max_symbol(using_mode ? mode_max : token_max),
        .adapt(using_mode || token_kind != 3'd7), .finish(finish && state == CODING),
        .finish_ready(lane_finish_ready), .done, .error, .read_address, .read_data, .size
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            seed_address <= 0;
        end else case (state)
            IDLE: if (start_valid) begin
                seed_address <= 0;
                state <= INITIALIZE;
            end
            INITIALIZE: if (seed_ready) begin
                seed_address <= seed_address + 1'b1;
                if (seed_address == CDF_ADDR'(CDF_COUNT-1)) state <= START;
            end
            START: state <= CODING;
            CODING: if (done || error) state <= IDLE;
            default: state <= IDLE;
        endcase
    end
endmodule
