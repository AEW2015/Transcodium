module avc_cabac_window_tb #(
    parameter bit FUSE_COMMAND = 1'b0
) (
    input logic clk, rst,
    input logic start_valid,
    output logic start_ready, start_done, start_error,
    input logic fill_valid,
    output logic fill_ready,
    input logic [7:0] fill_data,
    input logic [3:0] fill_count,
    output logic [3:0] take_count,
    input logic source_end,
    output logic truncated,
    input logic cmd_valid,
    output logic cmd_ready,
    input logic [1:0] cmd_mode,
    input logic [5:0] cmd_state,
    input logic cmd_mps,
    output logic rsp_valid,
    input logic rsp_ready,
    output logic rsp_bin, rsp_context_valid,
    output logic [5:0] rsp_state,
    output logic rsp_mps, rsp_error,
    output logic [8:0] cod_range, cod_offset
);
    logic [8:0] window_data;
    logic [3:0] window_count;
    logic source_wait;
    assign truncated = source_end && source_wait;

    avc_cabac_window_reservoir #(.BITS(24)) reservoir (
        .clk, .clear(rst), .fill_valid, .fill_ready, .fill_data, .fill_count, .take_count, .window_data, .window_count
    );
    avc_cabac_bin_decoder_window #(.FUSE_COMMAND(FUSE_COMMAND)) decoder (
        .clk, .rst, .start_valid, .start_ready, .start_done, .start_error, .window_data, .window_count, .take_count,
        .source_wait, .cmd_valid, .cmd_ready, .cmd_mode, .cmd_state, .cmd_mps, .rsp_valid, .rsp_ready, .rsp_bin,
        .rsp_context_valid, .rsp_state, .rsp_mps, .rsp_error, .cod_range, .cod_offset
    );
endmodule
