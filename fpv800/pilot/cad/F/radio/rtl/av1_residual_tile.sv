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
    localparam int CDF_COUNT = MODE_SYNTAX ? 1024 : 512,
    localparam int CDF_ADDR = $clog2(CDF_COUNT)
) (
    input logic clk, reset, coarse,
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
    output logic byte_valid, byte_last,
    output logic [7:0] byte_data,
    input logic byte_ready
);
    typedef enum logic [1:0] {IDLE, INITIALIZE, START, CODING} state_t;
    state_t state;
    logic [CDF_ADDR-1:0] seed_address;
    logic seed_ready, lane_ready, lane_finish_ready;
    wire using_mode = MODE_SYNTAX && mode_valid;
    wire [CDF_ADDR-1:0] address = using_mode ? CDF_ADDR'(mode_address) :
                                     CDF_ADDR'({chroma,token_kind,token_context});

    // Buffer complete entropy commands. The CDF bank sees exactly the
    // submitted order, while sign runs and loading the next plane can
    // overlap the arithmetic writer. The final flush waits for both stages.
    (* ram_style = "distributed" *) logic [18:0] commands [0:63];
    logic [6:0] rd, wr;
    wire empty = rd == wr;
    wire full = (rd[5:0] == wr[5:0]) && (rd[6] != wr[6]);
    wire enabled = !reset && !error && state == CODING;
    wire offer = using_mode || token_valid;
    wire push = enabled && offer && !full;
    // An inferred synchronous RAM may prefetch rd on the write edge.
    // Delay visibility of the new command until a clean read has occurred.
    // Keep empty and full tied to the actual pointers for drain and credit.
    logic [6:0] readable_wr;
    wire issue = enabled && rd != readable_wr;
    wire [18:0] command = commands[rd[5:0]];
    assign start_ready = !reset && state == IDLE;
    assign token_ready = enabled && !full && !using_mode;
    assign mode_ready = MODE_SYNTAX && enabled && !full;
    assign finish_ready = enabled && !offer && empty && lane_finish_ready;

    always_ff @(posedge clk) begin
        if (reset || state == START) begin
            wr <= 0;
            rd <= 0;
            readable_wr <= 0;
        end else begin
            readable_wr <= wr;
            if (push) begin
                commands[wr[5:0]] <= {address, using_mode ? mode_symbol : token_symbol,
                                      using_mode ? mode_max : token_max, using_mode || token_kind != 3'd7};
                wr <= wr + 1'b1;
            end
            if (issue && lane_ready) rd <= rd + 1'b1;
        end
    end

    av1_adaptive_tile #(
        .CONTEXT_ADDRESS_WIDTH(CDF_ADDR), .BYTE_ADDRESS_WIDTH(BYTE_ADDRESS_WIDTH),
        .PACKED_ULTRARAM(PACKED_ULTRARAM), .NO_FLUSH_FAST_PATH(NO_FLUSH_FAST_PATH),
        .RETIRE_NO_FLUSH_AT_COMMIT(RETIRE_NO_FLUSH_AT_COMMIT)
    ) lane (
        .coarse, .clk, .reset, .load_valid(state == INITIALIZE), .load_ready(seed_ready),
        .load_address(seed_address), .load_cdf(256'd0), .start(state == START),
        .in_valid(issue), .in_ready(lane_ready),
        .in_address(command[18:9]), .in_symbol(command[8:5]),
        .in_max_symbol(command[4:1]), .adapt(command[0]),
        .finish(finish && enabled && empty && !offer),
        .finish_ready(lane_finish_ready), .done, .error, .byte_valid, .byte_last, .byte_data, .byte_ready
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
                if (seed_address == CDF_ADDR'(404)) state <= START;
            end
            START: state <= CODING;
            CODING: if (done || error) state <= IDLE;
            default: state <= IDLE;
        endcase
    end
endmodule
