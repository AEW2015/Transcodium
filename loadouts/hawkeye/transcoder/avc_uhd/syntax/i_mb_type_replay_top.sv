module i_mb_type_replay_top (
    input  logic         clk, rst,
    input  logic         event_valid,
    output logic         event_ready,
    input  logic [143:0] event_prefix,
    input  logic [4:0]   event_prefix_bytes, event_cabac_start_byte,
    input  logic         event_prefix_last,
    input  logic         slice_data_valid,
    output logic         slice_data_ready,
    input  logic [23:0]  slice_data,
    input  logic [1:0]   slice_data_count,
    input  logic         slice_data_last, slice_finish,
    output logic         slice_complete, source_exhausted, slice_error,
    output logic         start_done, start_error,
    output logic [8:0]   cod_range, cod_offset,
    output logic [9:0]   bits_read,
    output logic [6:0]   context_updates,
    input  logic signed [6:0] slice_qpy,
    input  logic         mb_valid,
    output logic         mb_ready,
    input  logic [15:0]  mb_address,
    input  logic         mb_transform_8x8_allowed, update_ready,
    output logic         result_valid,
    input  logic         result_ready,
    output logic [15:0]  result_address,
    output logic [4:0]   result_mb_type,
    output logic         result_transform_8x8, result_error, result_cbp_valid,
    output logic [1:0]   result_intra16_mode, result_cbp_chroma,
    output logic [3:0]   result_cbp_luma,
    input  logic         prediction_enable,
    output logic         prediction_valid,
    input  logic         prediction_ready,
    output logic [15:0]  prediction_address,
    output logic         prediction_error, prediction_luma_valid,
    output logic [63:0]  prediction_luma_modes,
    output logic [1:0]   prediction_chroma_mode,
    input  logic         qp_enable,
    output logic         qp_valid,
    input  logic         qp_ready,
    output logic [15:0]  qp_address,
    output logic         qp_error, qp_delta_present,
    output logic [3:0]   qp_cbp_luma,
    output logic [1:0]   qp_cbp_chroma,
    output logic [5:0]   qp_y,
    output logic signed [6:0] qp_delta
);
    logic start_valid, start_ready, bit_valid, bit_ready, bit_data;
    logic lookup_valid, context_valid, update_valid;
    logic unused_rom_valid, unused_type_context_ready, unused_pred_context_ready, unused_qp_context_ready;
    logic [5:0] update_state, type_update_state, pred_update_state, qp_update_state;
    logic update_mps, type_update_mps, pred_update_mps, qp_update_mps;
    logic [8:0] lookup_index, update_index, type_lookup_index, pred_lookup_index, qp_lookup_index;
    logic [8:0] type_update_index, pred_update_index, qp_update_index;
    logic signed [7:0] coeff_m, coeff_n;
    logic [5:0] context_state, cmd_state, rsp_state, type_cmd_state, pred_cmd_state, qp_cmd_state, init_state;
    logic context_mps, cmd_mps, rsp_mps, type_cmd_mps, pred_cmd_mps, qp_cmd_mps, init_mps;
    logic cmd_valid, cmd_ready, rsp_valid, rsp_ready, rsp_bin, rsp_context_valid, rsp_error;
    logic type_cmd_valid, pred_cmd_valid, qp_cmd_valid, type_rsp_ready, pred_rsp_ready, qp_rsp_ready;
    logic [1:0] cmd_mode, type_cmd_mode, pred_cmd_mode, qp_cmd_mode;
    logic type_lookup_valid, pred_lookup_valid, qp_lookup_valid, type_update_valid, pred_update_valid, qp_update_valid;
    logic pred_active, pred_mb_valid, pred_mb_ready, type_result_ready, want_pred;
    logic qp_active, qp_mb_valid, qp_mb_ready, pred_result_ready, want_qp;
    logic [511:0] saved_context;
    logic [6:0] context_bank [0:511];
    logic cached_valid;
    logic [6:0] cached_context;

    assign lookup_valid = qp_active ? qp_lookup_valid : pred_active ? pred_lookup_valid : type_lookup_valid;
    assign lookup_index = qp_active ? qp_lookup_index : pred_active ? pred_lookup_index : type_lookup_index;
    assign update_valid = qp_active ? qp_update_valid : pred_active ? pred_update_valid : type_update_valid;
    assign update_index = qp_active ? qp_update_index : pred_active ? pred_update_index : type_update_index;
    assign update_state = qp_active ? qp_update_state : pred_active ? pred_update_state : type_update_state;
    assign update_mps = qp_active ? qp_update_mps : pred_active ? pred_update_mps : type_update_mps;
    assign cmd_valid = qp_active ? qp_cmd_valid : pred_active ? pred_cmd_valid : type_cmd_valid;
    assign cmd_mode = qp_active ? qp_cmd_mode : pred_active ? pred_cmd_mode : type_cmd_mode;
    assign cmd_state = qp_active ? qp_cmd_state : pred_active ? pred_cmd_state : type_cmd_state;
    assign cmd_mps = qp_active ? qp_cmd_mps : pred_active ? pred_cmd_mps : type_cmd_mps;
    assign rsp_ready = qp_active ? qp_rsp_ready : pred_active ? pred_rsp_ready : type_rsp_ready;
    assign context_state = cached_valid ? cached_context[6:1] : init_state;
    assign context_mps = cached_valid ? cached_context[0] : init_mps;
    assign want_pred = prediction_enable && !result_error && result_mb_type < 25;
    assign type_result_ready = result_ready && (!want_pred || pred_mb_ready);
    assign pred_mb_valid = result_valid && result_ready && want_pred;
    assign want_qp = qp_enable && !prediction_error;
    assign pred_result_ready = prediction_ready && (!want_qp || qp_mb_ready);
    assign qp_mb_valid = prediction_valid && prediction_ready && want_qp;

    avc_cabac_slice_feeder feeder (.slice_data_error(1'b0), .*);
    avc_cabac_bin_decoder decoder (.*);
    avc_cabac_context_rom coeff (
        .clk, .rst, .req_valid(lookup_valid), .req_model(2'd0), .req_context({1'b0, lookup_index}),
        .rsp_valid(unused_rom_valid), .coeff_valid(context_valid), .coeff_m, .coeff_n
    );
    avc_cabac_context_init initializer (.coeff_m, .coeff_n, .slice_qpy,
        .context_state(init_state), .context_mps(init_mps));
    avc_cabac_i_mb_type syntax (
        .left_available(1'b0), .left_i16_or_pcm(1'b0), .left_transform_8x8(1'b0),
        .top_available(1'b0), .top_i16_or_pcm(1'b0), .top_transform_8x8(1'b0),
        .lookup_valid(type_lookup_valid), .lookup_index(type_lookup_index), .lookup_ready(1'b1),
        .context_ready(unused_type_context_ready),
        .update_valid(type_update_valid), .update_index(type_update_index), .update_state(type_update_state),
        .update_mps(type_update_mps), .cmd_valid(type_cmd_valid), .cmd_mode(type_cmd_mode),
        .cmd_state(type_cmd_state), .cmd_mps(type_cmd_mps), .rsp_ready(type_rsp_ready),
        .result_ready(type_result_ready), .*
    );
    avc_cabac_i_pred prediction (
        .mb_valid(pred_mb_valid), .mb_ready(pred_mb_ready), .mb_address(result_address),
        .mb_type(result_mb_type), .mb_transform_8x8(result_transform_8x8),
        .left_available(1'b0), .top_available(1'b0), .left_luma_modes(16'd0), .top_luma_modes(16'd0),
        .left_nonzero_chroma(1'b0), .top_nonzero_chroma(1'b0),
        .lookup_valid(pred_lookup_valid), .lookup_index(pred_lookup_index), .lookup_ready(1'b1),
        .context_ready(unused_pred_context_ready),
        .update_valid(pred_update_valid), .update_index(pred_update_index), .update_state(pred_update_state),
        .update_mps(pred_update_mps), .cmd_valid(pred_cmd_valid), .cmd_mode(pred_cmd_mode),
        .cmd_state(pred_cmd_state), .cmd_mps(pred_cmd_mps), .rsp_ready(pred_rsp_ready),
        .result_valid(prediction_valid), .result_ready(pred_result_ready), .result_address(prediction_address),
        .result_error(prediction_error), .result_luma_modes_valid(prediction_luma_valid),
        .result_luma_modes(prediction_luma_modes), .result_chroma_mode(prediction_chroma_mode), .*
    );
    avc_cabac_i_cbp_qp cbp_qp (
        .mb_valid(qp_mb_valid), .mb_ready(qp_mb_ready), .mb_address(prediction_address), .mb_type(result_mb_type),
        .mb_i16_cbp_luma(result_cbp_luma), .mb_i16_cbp_chroma(result_cbp_chroma),
        .previous_qp_y(slice_qpy[5:0]), .previous_delta_nonzero(1'b0),
        .left_available(1'b0), .top_available(1'b0), .left_pcm(1'b0), .top_pcm(1'b0),
        .left_luma_right_edge(2'd0), .top_luma_bottom_edge(2'd0), .left_cbp_chroma(2'd0), .top_cbp_chroma(2'd0),
        .lookup_valid(qp_lookup_valid), .lookup_index(qp_lookup_index), .lookup_ready(1'b1),
        .context_ready(unused_qp_context_ready), .update_valid(qp_update_valid), .update_index(qp_update_index),
        .update_state(qp_update_state), .update_mps(qp_update_mps), .cmd_valid(qp_cmd_valid),
        .cmd_mode(qp_cmd_mode), .cmd_state(qp_cmd_state), .cmd_mps(qp_cmd_mps), .rsp_ready(qp_rsp_ready),
        .result_valid(qp_valid), .result_ready(qp_ready), .result_address(qp_address),
        .result_error(qp_error), .result_delta_present(qp_delta_present),
        .result_cbp_luma(qp_cbp_luma), .result_cbp_chroma(qp_cbp_chroma), .result_qp_y(qp_y),
        .result_qp_delta(qp_delta), .*
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            bits_read <= 0;
            context_updates <= 0;
            saved_context <= 0;
            cached_valid <= 0;
            cached_context <= 0;
            pred_active <= 0;
            qp_active <= 0;
        end else begin
            if (bit_valid && bit_ready) bits_read <= bits_read + 1'b1;
            if (lookup_valid) begin
                cached_valid <= saved_context[lookup_index];
                cached_context <= context_bank[lookup_index];
            end
            if (update_valid && update_ready) begin
                saved_context[update_index] <= 1;
                context_bank[update_index] <= {update_state, update_mps};
                context_updates <= context_updates + 1'b1;
            end
            if (pred_mb_valid && pred_mb_ready) pred_active <= 1;
            if (prediction_valid && pred_result_ready) pred_active <= 0;
            if (qp_mb_valid && qp_mb_ready) qp_active <= 1;
            if (qp_valid && qp_ready) qp_active <= 0;
        end
    end
endmodule
