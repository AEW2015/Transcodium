module avc_cabac_slice_feeder_test_top (
    input  logic         clk,
    input  logic         rst,
    input  logic         event_valid,
    output logic         event_ready,
    input  logic [143:0] event_prefix,
    input  logic [4:0]   event_prefix_bytes,
    input  logic [4:0]   event_cabac_start_byte,
    input  logic         event_prefix_last,
    input  logic         slice_data_valid,
    output logic         slice_data_ready,
    input  logic [23:0]  slice_data,
    input  logic [1:0]   slice_data_count,
    input  logic         slice_data_last,
    input  logic         slice_data_error,
    input  logic         slice_finish,
    output logic         slice_complete,
    output logic         source_exhausted,
    output logic         slice_error,
    input  logic         use_decoder,
    input  logic         mock_start_ready,
    input  logic         mock_bit_ready,
    output logic         start_valid,
    output logic         start_ready,
    output logic         bit_valid,
    output logic         bit_ready,
    output logic         bit_data,
    output logic         decoder_start_done,
    output logic         decoder_start_error,
    output logic [8:0]   cod_range,
    output logic [8:0]   cod_offset,
    input  logic [1:0]   slice_model,
    input  logic signed [6:0] slice_qpy,
    input  logic         mb_valid,
    output logic         mb_ready,
    input  logic [15:0]  mb_address,
    input  logic [3:0]   mb_slice_type,
    output logic         result_valid,
    input  logic         result_ready,
    output logic [15:0]  result_address,
    output logic         result_skipped,
    output logic         result_error,
    output logic         result_context_valid,
    output logic [8:0]   result_context_index
);
    logic decoder_start_ready, decoder_bit_ready;
    logic lookup_valid, unused_init_valid, context_valid, unused_context_ready;
    logic [8:0] lookup_index;
    logic signed [7:0] coeff_m, coeff_n;
    logic [5:0] context_state, cmd_state, rsp_state, unused_result_state;
    logic context_mps, cmd_mps, rsp_mps, unused_result_mps;
    logic cmd_valid, cmd_ready, rsp_valid, rsp_ready, rsp_bin, rsp_context_valid, rsp_error;
    logic [1:0] cmd_mode;

    assign start_ready = use_decoder ? decoder_start_ready : mock_start_ready;
    assign bit_ready = use_decoder ? decoder_bit_ready : mock_bit_ready;

    avc_cabac_slice_feeder feeder (.*);
    avc_cabac_bin_decoder decoder (
        .clk, .rst, .start_valid(start_valid && use_decoder), .start_ready(decoder_start_ready),
        .start_done(decoder_start_done), .start_error(decoder_start_error),
        .bit_valid(bit_valid && use_decoder), .bit_ready(decoder_bit_ready), .bit_data, .cmd_valid, .cmd_ready,
        .cmd_mode, .cmd_state, .cmd_mps, .rsp_valid, .rsp_ready, .rsp_bin, .rsp_context_valid, .rsp_state, .rsp_mps, .rsp_error,
        .cod_range, .cod_offset
    );

    avc_cabac_context_rom coeff (
        .clk, .rst, .req_valid(lookup_valid), .req_model(slice_model), .req_context({1'b0, lookup_index}),
        .rsp_valid(unused_init_valid), .coeff_valid(context_valid), .coeff_m, .coeff_n
    );
    avc_cabac_context_init initializer (.coeff_m, .coeff_n, .slice_qpy, .context_state, .context_mps);
    avc_cabac_mb_skip skip (
        .clk, .rst, .mb_valid, .mb_ready, .mb_address, .mb_slice_type,
        .left_available(1'b0), .left_skipped(1'b0), .top_available(1'b0), .top_skipped(1'b0),
        .lookup_valid, .lookup_ready(1'b1), .lookup_index, .context_valid, .context_ready(unused_context_ready),
        .context_state, .context_mps, .cmd_valid, .cmd_ready, .cmd_mode, .cmd_state, .cmd_mps,
        .rsp_valid, .rsp_ready, .rsp_bin, .rsp_context_valid, .rsp_state, .rsp_mps, .rsp_error,
        .result_valid, .result_ready, .result_address, .result_skipped, .result_error, .result_context_valid,
        .result_context_index, .result_state(unused_result_state), .result_mps(unused_result_mps)
    );
endmodule
