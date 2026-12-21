// Resume an embedded I_NxN macroblock on the P slice's live CABAC engine.
// The raster caller supplies non-NxN neighbors, with DC intra mode predictors.
module avc_cabac_p_intra8_handoff (
    input logic clk, rst,
    input logic start_valid,
    output logic start_ready, active,
    input logic [15:0] mb_address,
    input logic left_available, top_available, left_transform_8x8, top_transform_8x8,
    input logic [1:0] left_luma_right_edge, top_luma_bottom_edge, left_chroma_pattern, top_chroma_pattern,
    input logic [1:0] left_chroma_dc_coded, top_chroma_dc_coded,
    input logic [3:0] left_chroma_ac_coded, top_chroma_ac_coded,
    input logic [5:0] previous_qp,
    input logic previous_qp_delta_nonzero,

    output logic lookup_valid,
    output logic [8:0] lookup_index,
    input logic context_valid,
    input logic [5:0] context_state,
    input logic context_mps,
    output logic update_valid,
    input logic update_ready,
    output logic [8:0] update_index,
    output logic [5:0] update_state,
    output logic update_mps,
    output logic cmd_valid,
    input logic cmd_ready,
    output logic [1:0] cmd_mode,
    output logic [5:0] cmd_state,
    output logic cmd_mps,
    input logic rsp_valid,
    output logic rsp_ready,
    input logic rsp_bin, rsp_context_valid, rsp_error,
    input logic [5:0] rsp_state,
    input logic rsp_mps,

    output logic transform_valid, modes_valid,
    output logic [63:0] luma_modes,
    output logic [1:0] chroma_mode,
    output logic header_valid,
    input logic header_ready,
    output logic [3:0] luma_pattern,
    output logic [1:0] chroma_pattern,
    output logic [5:0] qp,
    output logic signed [6:0] qp_delta,
    output logic block_valid,
    input logic block_ready,
    output logic [3:0] block_index,
    output logic block_coded,
    output logic [63:0] block_significant,
    output logic [1023:0] block_levels,
    output logic block_last,
    output logic end_valid,
    input logic end_ready,
    output logic end_of_slice, end_error
);
    typedef enum logic [3:0] {IDLE, TRANSFORM, TRANSFORM_RSP, PRED_START, PRED, QP_START, QP,
                             HEADER, RESIDUAL, TERMINATE, TERMINATE_RSP, RESULT} phase_t;
    typedef enum logic [1:0] {BRIDGE, PRED_WORKER, QP_WORKER} owner_t;
    phase_t phase;
    owner_t owner;
    logic [2:0] worker_lookup, worker_update, worker_cmd, worker_mps, worker_rsp;
    logic [2:0] worker_update_mps;
    logic [8:0] worker_lookup_index[3], worker_update_index[3];
    logic [5:0] worker_update_state[3], worker_cmd_state[3];
    logic [1:0] worker_cmd_mode[3];
    logic request_valid, request_ready, response_valid, response_ready, response_bin, response_error;
    logic [1:0] request_mode;
    logic [8:0] request_context, transform_context;
    logic residual_req, residual_rsp, residual_start_ready, residual_valid, residual_error;
    logic [1:0] residual_mode;
    logic [8:0] residual_context;
    logic pred_ready, pred_result, pred_error, qp_ready, qp_result, qp_error;

    assign start_ready = !rst && phase == IDLE;
    assign active = phase != IDLE;
    assign owner = phase == PRED ? PRED_WORKER : phase == QP ? QP_WORKER : BRIDGE;
    assign lookup_valid = worker_lookup[owner];
    assign lookup_index = worker_lookup_index[owner];
    assign update_valid = worker_update[owner] && update_ready;
    assign update_index = worker_update_index[owner];
    assign update_state = worker_update_state[owner];
    assign update_mps = worker_update_mps[owner];
    assign cmd_valid = worker_cmd[owner];
    assign cmd_mode = worker_cmd_mode[owner];
    assign cmd_state = worker_cmd_state[owner];
    assign cmd_mps = worker_mps[owner];
    assign rsp_ready = worker_rsp[owner] && update_ready;

    assign transform_context = 9'd399 + 9'(left_available && left_transform_8x8) + 9'(top_available && top_transform_8x8);
    assign request_valid = phase inside {TRANSFORM, TERMINATE} || (phase == RESIDUAL && residual_req);
    assign request_mode = phase == TERMINATE ? 2'd2 : phase == RESIDUAL ? residual_mode : 2'd0;
    assign request_context = phase == TRANSFORM ? transform_context : residual_context;
    assign response_ready = phase inside {TRANSFORM_RSP, TERMINATE_RSP} || (phase == RESIDUAL && residual_rsp);
    assign transform_valid = phase == TRANSFORM_RSP && response_valid && response_bin && !response_error;
    assign modes_valid = phase == PRED && pred_result && !pred_error;
    assign header_valid = phase == HEADER && residual_start_ready;
    assign block_valid = phase == RESIDUAL && residual_valid;
    assign end_valid = phase == RESULT;

    avc_cabac_residual_context bridge (
        .clk, .rst, .request_valid, .request_ready, .request_mode, .request_context,
        .response_valid, .response_ready, .response_bin, .response_error,
        .lookup_valid(worker_lookup[BRIDGE]), .lookup_index(worker_lookup_index[BRIDGE]),
        .context_valid, .context_state, .context_mps,
        .update_valid(worker_update[BRIDGE]), .update_index(worker_update_index[BRIDGE]),
        .update_state(worker_update_state[BRIDGE]), .update_mps(worker_update_mps[BRIDGE]),
        .cmd_valid(worker_cmd[BRIDGE]), .cmd_ready(owner == BRIDGE && cmd_ready), .cmd_mode(worker_cmd_mode[BRIDGE]),
        .cmd_state(worker_cmd_state[BRIDGE]), .cmd_mps(worker_mps[BRIDGE]),
        .rsp_valid(owner == BRIDGE && rsp_valid && update_ready), .rsp_ready(worker_rsp[BRIDGE]),
        .rsp_bin, .rsp_context_valid, .rsp_state, .rsp_mps, .rsp_error
    );

    avc_cabac_i_pred predict (
        .clk, .rst, .mb_valid(phase == PRED_START), .mb_ready(pred_ready), .mb_address,
        .mb_type(5'd0), .mb_transform_8x8(1'b1), .left_available, .top_available,
        .left_luma_modes(16'h2222), .top_luma_modes(16'h2222),
        .left_nonzero_chroma(1'b0), .top_nonzero_chroma(1'b0),
        .lookup_valid(worker_lookup[PRED_WORKER]), .lookup_ready(1'b1), .lookup_index(worker_lookup_index[PRED_WORKER]),
        .context_valid, .context_ready(), .context_state, .context_mps,
        .update_valid(worker_update[PRED_WORKER]), .update_ready, .update_index(worker_update_index[PRED_WORKER]),
        .update_state(worker_update_state[PRED_WORKER]), .update_mps(worker_update_mps[PRED_WORKER]),
        .cmd_valid(worker_cmd[PRED_WORKER]), .cmd_ready(phase == PRED && cmd_ready), .cmd_mode(worker_cmd_mode[PRED_WORKER]),
        .cmd_state(worker_cmd_state[PRED_WORKER]), .cmd_mps(worker_mps[PRED_WORKER]),
        .rsp_valid(phase == PRED && rsp_valid && update_ready), .rsp_ready(worker_rsp[PRED_WORKER]),
        .rsp_bin, .rsp_context_valid, .rsp_state, .rsp_mps, .rsp_error,
        .result_valid(pred_result), .result_ready(phase == PRED), .result_address(), .result_error(pred_error),
        .result_luma_modes_valid(), .result_luma_modes(luma_modes), .result_chroma_mode(chroma_mode)
    );

    avc_cabac_i_cbp_qp quantizer (
        .clk, .rst, .mb_valid(phase == QP_START), .mb_ready(qp_ready), .mb_address,
        .mb_type(5'd0), .mb_i16_cbp_luma('0), .mb_i16_cbp_chroma('0),
        .previous_qp_y(previous_qp), .previous_delta_nonzero(previous_qp_delta_nonzero),
        .left_available, .top_available, .left_pcm(1'b0), .top_pcm(1'b0),
        .left_luma_right_edge, .top_luma_bottom_edge,
        .left_cbp_chroma(left_chroma_pattern), .top_cbp_chroma(top_chroma_pattern),
        .lookup_valid(worker_lookup[QP_WORKER]), .lookup_ready(1'b1), .lookup_index(worker_lookup_index[QP_WORKER]),
        .context_valid, .context_ready(), .context_state, .context_mps,
        .update_valid(worker_update[QP_WORKER]), .update_ready, .update_index(worker_update_index[QP_WORKER]),
        .update_state(worker_update_state[QP_WORKER]), .update_mps(worker_update_mps[QP_WORKER]),
        .cmd_valid(worker_cmd[QP_WORKER]), .cmd_ready(phase == QP && cmd_ready), .cmd_mode(worker_cmd_mode[QP_WORKER]),
        .cmd_state(worker_cmd_state[QP_WORKER]), .cmd_mps(worker_mps[QP_WORKER]),
        .rsp_valid(phase == QP && rsp_valid && update_ready), .rsp_ready(worker_rsp[QP_WORKER]),
        .rsp_bin, .rsp_context_valid, .rsp_state, .rsp_mps, .rsp_error,
        .result_valid(qp_result), .result_ready(phase == QP), .result_address(), .result_error(qp_error),
        .result_delta_present(), .result_cbp_luma(luma_pattern), .result_cbp_chroma(chroma_pattern),
        .result_qp_y(qp), .result_qp_delta(qp_delta)
    );

    avc_cabac_i8_macroblock420 residual (
        .clk, .rst, .start_valid(header_valid && header_ready), .start_ready(residual_start_ready),
        .luma_pattern, .chroma_pattern, .left_available, .top_available, .left_pcm(1'b0), .top_pcm(1'b0),
        .left_chroma_dc_coded, .top_chroma_dc_coded, .left_chroma_ac_coded, .top_chroma_ac_coded,
        .bin_req_valid(residual_req), .bin_req_ready(phase == RESIDUAL && request_ready),
        .bin_req_mode(residual_mode), .bin_req_context(residual_context),
        .bin_rsp_valid(phase == RESIDUAL && response_valid), .bin_rsp_ready(residual_rsp),
        .bin_rsp_value(response_bin), .bin_rsp_error(response_error),
        .block_valid(residual_valid), .block_ready(phase == RESIDUAL && block_ready), .block_index, .block_coded,
        .block_significant, .block_levels, .block_last, .block_error(residual_error)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
            end_of_slice <= 0;
            end_error <= 0;
        end else begin
            case (phase)
                IDLE: if (start_valid) begin
                    end_error <= 0;
                    end_of_slice <= 0;
                    phase <= TRANSFORM;
                end
                TRANSFORM: if (request_ready) phase <= TRANSFORM_RSP;
                TRANSFORM_RSP: if (response_valid) begin
                    if (response_error || !response_bin) begin
                        end_error <= 1;
                        phase <= RESULT;
                    end else phase <= PRED_START;
                end
                PRED_START: if (pred_ready) phase <= PRED;
                PRED: if (pred_result) begin
                    end_error <= pred_error;
                    phase <= pred_error ? RESULT : QP_START;
                end
                QP_START: if (qp_ready) phase <= QP;
                QP: if (qp_result) begin
                    end_error <= qp_error;
                    phase <= qp_error ? RESULT : HEADER;
                end
                HEADER: if (header_valid && header_ready) phase <= RESIDUAL;
                RESIDUAL: if (block_valid && block_ready && (block_last || residual_error)) begin
                    end_error <= residual_error;
                    phase <= residual_error ? RESULT : TERMINATE;
                end
                TERMINATE: if (request_ready) phase <= TERMINATE_RSP;
                TERMINATE_RSP: if (response_valid) begin
                    end_of_slice <= response_bin;
                    end_error <= response_error;
                    phase <= RESULT;
                end
                RESULT: if (end_ready) phase <= IDLE;
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
