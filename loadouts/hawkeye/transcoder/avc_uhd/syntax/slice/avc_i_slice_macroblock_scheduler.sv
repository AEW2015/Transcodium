// One progressive I slice without FMO or ASO, retaining the caller's CABAC context bank.
module avc_i_slice_macroblock_scheduler #(
    parameter int MB_COLUMNS = 240,
    parameter int MB_ROWS = 135,
    localparam int X_BITS = $clog2(MB_COLUMNS),
    localparam int Y_BITS = $clog2(MB_ROWS)
) (
    input  logic clk, rst,
    input  logic slice_valid,
    output logic slice_ready,
    input  logic [15:0] first_mb,
    input  logic [15:0] slice_tag,
    input  logic [5:0] slice_qpy,
    input  logic slice_transform_8x8_allowed,
    input  logic abort_slice,

    // The caller initializes arithmetic and the context bank once for this slice.
    output logic setup_valid,
    input  logic setup_ready,
    output logic [15:0] setup_first_mb, setup_tag,
    output logic [5:0] setup_qpy,

    output logic mb_valid,
    input  logic mb_ready,
    output logic [15:0] mb_address,
    output logic [X_BITS-1:0] mb_x,
    output logic [Y_BITS-1:0] mb_y,
    output logic mb_transform_8x8_allowed,
    output logic left_available, top_available, top_left_available, top_right_available,
    input  logic mb_retire_valid,
    output logic mb_retire_ready,
    input  logic [15:0] mb_retire_address,
    input  logic mb_retire_error,

    input  logic mb_cmd_valid,
    output logic mb_cmd_ready,
    input  logic [1:0] mb_cmd_mode,
    input  logic [5:0] mb_cmd_state,
    input  logic mb_cmd_mps,
    output logic mb_rsp_valid,
    input  logic mb_rsp_ready,
    output logic mb_rsp_bin, mb_rsp_context_valid,
    output logic [5:0] mb_rsp_state,
    output logic mb_rsp_mps, mb_rsp_error,

    output logic cabac_cmd_valid,
    input  logic cabac_cmd_ready,
    output logic [1:0] cabac_cmd_mode,
    output logic [5:0] cabac_cmd_state,
    output logic cabac_cmd_mps,
    input  logic cabac_rsp_valid,
    output logic cabac_rsp_ready,
    input  logic cabac_rsp_bin, cabac_rsp_context_valid,
    input  logic [5:0] cabac_rsp_state,
    input  logic cabac_rsp_mps, cabac_rsp_error,

    output logic slice_done_valid,
    input  logic slice_done_ready,
    output logic [15:0] slice_done_tag, slice_done_last_mb, slice_done_count,
    output logic [2:0] slice_done_error
);
    typedef enum logic [2:0] {IDLE, ROW_SEARCH, SETUP, ISSUE_MB, MB_WORK, TERMINATE_CMD, TERMINATE_RSP, DONE} phase_t;
    localparam logic [15:0] LAST_MB = 16'(MB_COLUMNS * MB_ROWS - 1);
    localparam logic [15:0] WIDTH = 16'(MB_COLUMNS);
    localparam logic [X_BITS-1:0] LAST_X = X_BITS'(MB_COLUMNS-1);
    localparam logic [1:0] TERMINATE = 2'd2;
    localparam logic [2:0] OK = 0, INVALID_SLICE = 1, INVALID_MB = 2, TERMINATE_ERROR = 3,
                           MISSING_END = 4, ABORTED = 5;

    phase_t phase;
    logic [15:0] row_remainder;
    logic [16:0] first_top_threshold;
    logic command_pending, mb_command, mb_response, macroblock_cabac_error;
    logic accept_mb_response;

    assign slice_ready = !rst && phase == IDLE;
    assign setup_valid = !rst && !abort_slice && phase == SETUP;
    assign mb_valid = !rst && !abort_slice && phase == ISSUE_MB;
    assign slice_done_valid = !rst && phase == DONE;
    assign slice_done_tag = setup_tag;

    assign left_available = mb_x != 0 && mb_address > setup_first_mb;
    assign top_available = mb_y != 0 && {1'b0, mb_address} >= first_top_threshold;
    assign top_left_available = mb_x != 0 && mb_y != 0 && {1'b0, mb_address} > first_top_threshold;
    assign top_right_available = mb_x != LAST_X && mb_y != 0 && {1'b0, mb_address} + 17'd1 >= first_top_threshold;

    assign mb_command = !rst && !abort_slice && phase == MB_WORK && !command_pending && !mb_retire_valid;
    assign mb_response = !rst && !abort_slice && phase == MB_WORK && command_pending;
    assign mb_cmd_ready = mb_command && cabac_cmd_ready;
    assign mb_rsp_valid = mb_response && cabac_rsp_valid;
    assign mb_rsp_bin = cabac_rsp_bin;
    assign mb_rsp_context_valid = cabac_rsp_context_valid;
    assign mb_rsp_state = cabac_rsp_state;
    assign mb_rsp_mps = cabac_rsp_mps;
    assign mb_rsp_error = cabac_rsp_error;
    assign accept_mb_response = mb_rsp_valid && mb_rsp_ready;
    assign mb_retire_ready = !rst && !abort_slice && phase == MB_WORK && (!command_pending || accept_mb_response);

    assign cabac_cmd_valid = (mb_command && mb_cmd_valid) || (!rst && !abort_slice && phase == TERMINATE_CMD);
    assign cabac_cmd_mode = phase == TERMINATE_CMD ? TERMINATE : mb_cmd_mode;
    assign cabac_cmd_state = phase == TERMINATE_CMD ? 6'd0 : mb_cmd_state;
    assign cabac_cmd_mps = phase == TERMINATE_CMD ? 1'b0 : mb_cmd_mps;
    assign cabac_rsp_ready = (mb_response && mb_rsp_ready) || (!rst && !abort_slice && phase == TERMINATE_RSP);

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
            command_pending <= 0;
        end else if (abort_slice && phase != IDLE && phase != DONE) begin
            phase <= DONE;
            command_pending <= 0;
            slice_done_error <= ABORTED;
        end else begin
            case (phase)
                IDLE: if (slice_valid) begin
                    setup_first_mb <= first_mb;
                    setup_tag <= slice_tag;
                    setup_qpy <= slice_qpy;
                    first_top_threshold <= {1'b0, first_mb} + {1'b0, WIDTH};
                    mb_transform_8x8_allowed <= slice_transform_8x8_allowed;
                    row_remainder <= first_mb;
                    mb_address <= first_mb;
                    mb_y <= 0;
                    slice_done_last_mb <= first_mb;
                    slice_done_count <= 0;
                    slice_done_error <= first_mb > LAST_MB || slice_qpy > 51 ? INVALID_SLICE : OK;
                    phase <= first_mb > LAST_MB || slice_qpy > 51 ? DONE : ROW_SEARCH;
                end
                ROW_SEARCH: begin
                    if (row_remainder >= WIDTH) begin
                        row_remainder <= row_remainder - WIDTH;
                        mb_y <= mb_y + Y_BITS'(1);
                    end else begin
                        mb_x <= X_BITS'(row_remainder);
                        phase <= SETUP;
                    end
                end
                SETUP: if (setup_ready) phase <= ISSUE_MB;
                ISSUE_MB: if (mb_ready) begin
                    macroblock_cabac_error <= 0;
                    phase <= MB_WORK;
                end
                MB_WORK: begin
                    if (accept_mb_response) begin
                        command_pending <= 0;
                        macroblock_cabac_error <= macroblock_cabac_error || cabac_rsp_error;
                    end
                    if (mb_cmd_valid && mb_cmd_ready) command_pending <= 1;
                    if (mb_retire_valid && mb_retire_ready) begin
                        if (mb_retire_error || mb_retire_address != mb_address || macroblock_cabac_error ||
                            (accept_mb_response && cabac_rsp_error)) begin
                            slice_done_error <= INVALID_MB;
                            phase <= DONE;
                        end else begin
                            slice_done_last_mb <= mb_address;
                            slice_done_count <= slice_done_count + 16'd1;
                            phase <= TERMINATE_CMD;
                        end
                    end
                end
                TERMINATE_CMD: if (cabac_cmd_ready) phase <= TERMINATE_RSP;
                TERMINATE_RSP: if (cabac_rsp_valid) begin
                    if (cabac_rsp_error || cabac_rsp_context_valid) begin
                        slice_done_error <= TERMINATE_ERROR;
                        phase <= DONE;
                    end else if (cabac_rsp_bin) begin
                        phase <= DONE;
                    end else if (mb_address == LAST_MB) begin
                        slice_done_error <= MISSING_END;
                        phase <= DONE;
                    end else begin
                        mb_address <= mb_address + 16'd1;
                        if (mb_x == LAST_X) begin
                            mb_x <= 0;
                            mb_y <= mb_y + Y_BITS'(1);
                        end else begin
                            mb_x <= mb_x + X_BITS'(1);
                        end
                        phase <= ISSUE_MB;
                    end
                end
                DONE: if (slice_done_ready) phase <= IDLE;
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
