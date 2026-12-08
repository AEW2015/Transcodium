// Native progressive 4:2:0 I16/I8 CABAC across a bounded prefix of a slice's first row.
// The VCL header parser supplies aligned RBSP. After each real terminate bin, the
// client can continue right on the same row or drain the remaining native suffix.
module avc_i_first_mb_entropy #(
    parameter int MAX_MACROBLOCKS = 1,
    parameter int MB_COLUMNS = 240,
    localparam int MB_COUNT_BITS = $clog2(MAX_MACROBLOCKS + 1)
) (
    input logic clk, rst,
    input logic event_valid,
    output logic event_ready,
    input logic [143:0] event_prefix,
    input logic [4:0] event_prefix_bytes, event_cabac_start_byte,
    input logic event_prefix_last,
    input logic [15:0] first_mb,
    input logic [5:0] slice_qpy,
    input logic transform_8x8_allowed,
    input logic slice_data_valid,
    output logic slice_data_ready,
    input logic [23:0] slice_data,
    input logic [1:0] slice_data_count,
    input logic slice_data_last, slice_data_error,

    output logic header_valid,
    input logic header_ready,
    output logic [15:0] mb_address,
    output logic [4:0] mb_type,
    output logic transform_8x8,
    output logic [1:0] intra16_mode, chroma_mode, cbp_chroma,
    output logic [63:0] luma_modes,
    output logic [3:0] cbp_luma,
    output logic [5:0] qp_y,
    output logic delta_present,
    output logic signed [6:0] qp_delta,

    output logic block_valid,
    input logic block_ready,
    output logic [4:0] block_index,
    output logic block_coded,
    output logic [63:0] block_significant,
    output logic [1023:0] block_levels,
    output logic block_last, block_error,
    output logic done_valid,
    input logic done_ready,
    output logic end_of_slice, done_error,
    output logic mb_terminate_valid, mb_terminate_end,
    output logic [15:0] bits_read,
    output logic [8:0] cod_range, cod_offset
);
    typedef enum logic [3:0] {IDLE, INIT, TYPE, PRED, QP, HEADER, RESIDUAL, TERMINATE_CMD,
                              TERMINATE_RSP, NEXT_TYPE, DRAIN, DONE} phase_t;
    phase_t phase;
    typedef enum logic [1:0] {TYPE_WORKER, PRED_WORKER, QP_WORKER, RESIDUAL_WORKER} owner_t;
    owner_t owner;

    logic start_valid, start_ready, start_done, start_error, bit_valid, bit_ready, bit_data;
    logic feeder_ready, slice_complete, slice_error, source_exhausted, local_rst;
    logic event_fire, type_start, pred_start, qp_start, residual_start;
    logic [2:0] syntax_ready, syntax_valid, syntax_error;
    logic [3:0] type_cbp_luma;
    logic [1:0] type_cbp_chroma;
    logic [5:0] initial_qp;
    logic allowed;
    logic [MB_COUNT_BITS-1:0] mb_ordinal;
    logic left_available, left_i16, left_transform_8x8, left_chroma_mode_nonzero, left_delta_nonzero;
    logic [5:0] left_qp;
    logic [15:0] left_modes;
    logic [3:0] left_luma_ac, left_chroma_ac;
    logic [1:0] left_luma_pattern, left_chroma_pattern, left_chroma_dc;
    logic left_luma_dc;
    logic [4:0] chroma_offset;
    logic can_continue;


    logic [3:0] lookup_valid, update_valid, worker_cmd_valid, worker_rsp_ready;
    logic [8:0] lookup_index[4], update_index[4];
    logic [5:0] update_state[4], worker_cmd_state[4];
    logic [3:0] update_mps, worker_cmd_mps;
    logic [1:0] worker_cmd_mode[4];
    logic rsp_valid, rsp_bin, rsp_context_valid, rsp_error, cmd_valid, cmd_ready, rsp_ready;
    logic [5:0] rsp_state;
    logic rsp_mps;
    logic [1:0] cmd_mode;
    logic [5:0] cmd_state;
    logic cmd_mps;
    logic context_lookup, context_known, rom_valid, context_valid, context_mps, initial_mps;
    logic [5:0] context_state, initial_state;
    logic signed [7:0] coeff_m, coeff_n;
    logic [6:0] cache, context_bank[512];
    logic [511:0] initialized;
    logic arithmetic_active, drained;
    logic [8:0] arithmetic_range, arithmetic_offset, terminal_range, terminal_offset;

    logic request_valid, request_ready, response_valid, response_ready, response_bin, response_error;
    logic [1:0] request_mode;
    logic [8:0] request_context;
    logic [1:0] residual_ready, residual_req, residual_rsp_ready, residual_valid;
    logic [1:0] residual_coded, residual_last, residual_error;
    logic [1:0] residual_mode[2];
    logic [8:0] residual_context[2];
    logic [3:0] i8_index;
    logic [4:0] i16_index;
    logic [63:0] i8_significant;
    logic [15:0] i16_significant;
    logic [1023:0] i8_levels;
    logic [255:0] i16_levels;

    assign cod_range = phase >= DRAIN ? terminal_range : arithmetic_range;
    assign cod_offset = phase >= DRAIN ? terminal_offset : arithmetic_offset;
    assign event_ready = phase == IDLE && feeder_ready;
    assign event_fire = event_valid && event_ready;
    assign local_rst = rst || phase == IDLE || phase == DRAIN || phase == DONE;
    assign type_start = (phase == INIT && start_done && !start_error) || phase == NEXT_TYPE;
    assign mb_terminate_valid = !rst && phase == TERMINATE_RSP && rsp_valid && !rsp_error;
    assign mb_terminate_end = rsp_bin;
    assign can_continue = MAX_MACROBLOCKS > 1 && mb_ordinal < MB_COUNT_BITS'(MAX_MACROBLOCKS - 1) &&
                          mb_address % 16'(MB_COLUMNS) != 16'(MB_COLUMNS - 1);
    assign chroma_offset = block_index - (transform_8x8 ? 5'd4 : 5'd17);

    assign pred_start = phase == TYPE && syntax_valid[0] && !syntax_error[0] && mb_type < 25 &&
                        (mb_type != 0 || transform_8x8);
    assign qp_start = phase == PRED && syntax_valid[1] && !syntax_error[1];
    assign header_valid = !rst && phase == HEADER;
    assign residual_start = header_valid && header_ready;
    assign done_valid = !rst && phase == DONE;
    assign context_lookup = arithmetic_active && lookup_valid[owner];
    assign {context_state, context_mps} = context_known ? cache : {initial_state, initial_mps};
    assign arithmetic_active = phase == TYPE || phase == PRED || phase == QP || phase == RESIDUAL;

    always_comb begin
        case (phase)
            TYPE: owner = TYPE_WORKER;
            PRED: owner = PRED_WORKER;
            QP: owner = QP_WORKER;
            default: owner = RESIDUAL_WORKER;
        endcase
    end

    assign cmd_valid = phase == TERMINATE_CMD || (arithmetic_active && worker_cmd_valid[owner]);
    assign cmd_mode = phase == TERMINATE_CMD ? 2'd2 : worker_cmd_mode[owner];
    assign cmd_state = phase == TERMINATE_CMD ? '0 : worker_cmd_state[owner];
    assign cmd_mps = phase == TERMINATE_CMD ? 1'b0 : worker_cmd_mps[owner];
    assign rsp_ready = phase == TERMINATE_RSP || (arithmetic_active && worker_rsp_ready[owner]);
    assign request_valid = phase == RESIDUAL && residual_req[transform_8x8];
    assign request_mode = residual_mode[transform_8x8];
    assign request_context = residual_context[transform_8x8];
    assign response_ready = phase == RESIDUAL && residual_rsp_ready[transform_8x8];

    assign block_valid = !rst && phase == RESIDUAL && residual_valid[transform_8x8];
    assign block_index = transform_8x8 ? {1'b0, i8_index} : i16_index;
    assign block_coded = residual_coded[transform_8x8];
    assign block_significant = transform_8x8 ? i8_significant : {48'd0, i16_significant};
    assign block_levels = transform_8x8 ? i8_levels : {768'd0, i16_levels};
    assign block_last = residual_last[transform_8x8];
    assign block_error = residual_error[transform_8x8];

    avc_cabac_slice_feeder feeder (
        .clk, .rst, .event_valid(event_fire), .event_ready(feeder_ready), .event_prefix, .event_prefix_bytes,
        .event_cabac_start_byte, .event_prefix_last, .slice_data_valid, .slice_data_ready, .slice_data,
        .slice_data_count, .slice_data_last, .slice_data_error, .start_valid, .start_ready, .bit_valid, .bit_ready,
        .bit_data, .slice_finish(phase == DRAIN), .slice_complete, .source_exhausted, .slice_error
    );
    avc_cabac_bin_decoder decoder (
        .clk, .rst(local_rst), .start_valid, .start_ready, .start_done, .start_error, .bit_valid, .bit_ready, .bit_data,
        .cmd_valid, .cmd_ready, .cmd_mode, .cmd_state, .cmd_mps, .rsp_valid, .rsp_ready, .rsp_bin, .rsp_context_valid,
        .rsp_state, .rsp_mps, .rsp_error, .cod_range(arithmetic_range), .cod_offset(arithmetic_offset)
    );
    avc_cabac_context_rom rom (
        .clk, .rst(local_rst), .req_valid(context_lookup), .req_model(2'd0),
        .req_context({1'b0, lookup_index[owner]}), .rsp_valid(rom_valid), .coeff_valid(context_valid), .coeff_m, .coeff_n
    );
    avc_cabac_context_init initialize (
        .coeff_m, .coeff_n, .slice_qpy($signed({1'b0, initial_qp})), .context_state(initial_state),
        .context_mps(initial_mps)
    );

    avc_cabac_i_mb_type type_worker (
        .clk, .rst(local_rst), .mb_valid(type_start), .mb_ready(syntax_ready[0]), .mb_address,
        .mb_transform_8x8_allowed(allowed),
        .left_available, .left_i16_or_pcm(left_i16), .left_transform_8x8,
        .top_available(1'b0), .top_i16_or_pcm(1'b0), .top_transform_8x8(1'b0),
        .lookup_valid(lookup_valid[0]), .lookup_ready(1'b1), .lookup_index(lookup_index[0]),
        .context_valid, .context_ready(), .context_state, .context_mps,
        .update_valid(update_valid[0]), .update_ready(1'b1), .update_index(update_index[0]),
        .update_state(update_state[0]), .update_mps(update_mps[0]),
        .cmd_valid(worker_cmd_valid[0]), .cmd_ready(phase == TYPE && cmd_ready), .cmd_mode(worker_cmd_mode[0]),
        .cmd_state(worker_cmd_state[0]), .cmd_mps(worker_cmd_mps[0]), .rsp_valid(phase == TYPE && rsp_valid),
        .rsp_ready(worker_rsp_ready[0]), .rsp_bin, .rsp_context_valid, .rsp_state, .rsp_mps, .rsp_error,
        .result_valid(syntax_valid[0]), .result_ready(phase == TYPE), .result_address(), .result_mb_type(mb_type),
        .result_transform_8x8(transform_8x8), .result_error(syntax_error[0]), .result_cbp_valid(),
        .result_intra16_mode(intra16_mode), .result_cbp_chroma(type_cbp_chroma), .result_cbp_luma(type_cbp_luma)
    );

    avc_cabac_i_pred pred_worker (
        .clk, .rst(local_rst), .mb_valid(pred_start), .mb_ready(syntax_ready[1]), .mb_address,
        .mb_type, .mb_transform_8x8(transform_8x8), .left_available, .top_available(1'b0),
        .left_luma_modes(left_modes), .top_luma_modes('0), .left_nonzero_chroma(left_chroma_mode_nonzero),
        .top_nonzero_chroma(1'b0),
        .lookup_valid(lookup_valid[1]), .lookup_ready(1'b1), .lookup_index(lookup_index[1]),
        .context_valid, .context_ready(), .context_state, .context_mps,
        .update_valid(update_valid[1]), .update_ready(1'b1), .update_index(update_index[1]),
        .update_state(update_state[1]), .update_mps(update_mps[1]),
        .cmd_valid(worker_cmd_valid[1]), .cmd_ready(phase == PRED && cmd_ready), .cmd_mode(worker_cmd_mode[1]),
        .cmd_state(worker_cmd_state[1]), .cmd_mps(worker_cmd_mps[1]), .rsp_valid(phase == PRED && rsp_valid),
        .rsp_ready(worker_rsp_ready[1]), .rsp_bin, .rsp_context_valid, .rsp_state, .rsp_mps, .rsp_error,
        .result_valid(syntax_valid[1]), .result_ready(phase == PRED), .result_address(), .result_error(syntax_error[1]),
        .result_luma_modes_valid(), .result_luma_modes(luma_modes), .result_chroma_mode(chroma_mode)
    );

    avc_cabac_i_cbp_qp qp_worker (
        .clk, .rst(local_rst), .mb_valid(qp_start), .mb_ready(syntax_ready[2]), .mb_address, .mb_type,
        .mb_i16_cbp_luma(type_cbp_luma), .mb_i16_cbp_chroma(type_cbp_chroma),
        .previous_qp_y(left_available ? left_qp : initial_qp), .previous_delta_nonzero(left_available && left_delta_nonzero),
        .left_available, .top_available(1'b0), .left_pcm(1'b0), .top_pcm(1'b0),
        .left_luma_right_edge(left_luma_pattern), .top_luma_bottom_edge('0), .left_cbp_chroma(left_chroma_pattern),
        .top_cbp_chroma('0),
        .lookup_valid(lookup_valid[2]), .lookup_ready(1'b1), .lookup_index(lookup_index[2]),
        .context_valid, .context_ready(), .context_state, .context_mps,
        .update_valid(update_valid[2]), .update_ready(1'b1), .update_index(update_index[2]),
        .update_state(update_state[2]), .update_mps(update_mps[2]),
        .cmd_valid(worker_cmd_valid[2]), .cmd_ready(phase == QP && cmd_ready), .cmd_mode(worker_cmd_mode[2]),
        .cmd_state(worker_cmd_state[2]), .cmd_mps(worker_cmd_mps[2]), .rsp_valid(phase == QP && rsp_valid),
        .rsp_ready(worker_rsp_ready[2]), .rsp_bin, .rsp_context_valid, .rsp_state, .rsp_mps, .rsp_error,
        .result_valid(syntax_valid[2]), .result_ready(phase == QP), .result_address(), .result_error(syntax_error[2]),
        .result_delta_present(delta_present), .result_cbp_luma(cbp_luma), .result_cbp_chroma(cbp_chroma),
        .result_qp_y(qp_y), .result_qp_delta(qp_delta)
    );

    avc_cabac_residual_context bridge (
        .clk, .rst(local_rst), .request_valid, .request_ready, .request_mode, .request_context,
        .response_valid, .response_ready, .response_bin, .response_error,
        .lookup_valid(lookup_valid[3]), .lookup_index(lookup_index[3]), .context_valid, .context_state, .context_mps,
        .update_valid(update_valid[3]), .update_index(update_index[3]), .update_state(update_state[3]), .update_mps(update_mps[3]),
        .cmd_valid(worker_cmd_valid[3]), .cmd_ready(phase == RESIDUAL && cmd_ready), .cmd_mode(worker_cmd_mode[3]),
        .cmd_state(worker_cmd_state[3]), .cmd_mps(worker_cmd_mps[3]), .rsp_valid(phase == RESIDUAL && rsp_valid),
        .rsp_ready(worker_rsp_ready[3]), .rsp_bin, .rsp_context_valid, .rsp_state, .rsp_mps, .rsp_error
    );

    avc_cabac_i16_macroblock420 intra16 (
        .clk, .rst(local_rst), .start_valid(residual_start && !transform_8x8), .start_ready(residual_ready[0]),
        .luma_pattern(cbp_luma), .chroma_pattern(cbp_chroma),
        .left_available, .left_pcm(1'b0), .left_i16, .left_luma_dc_coded(left_luma_dc),
        .top_available(1'b0), .top_pcm(1'b0), .top_i16(1'b0), .top_luma_dc_coded(1'b0),
        .left_luma_ac_coded(left_luma_ac), .top_luma_ac_coded('0),
        .left_chroma_dc_coded(left_chroma_dc), .top_chroma_dc_coded('0),
        .left_chroma_ac_coded(left_chroma_ac), .top_chroma_ac_coded('0),
        .bin_req_valid(residual_req[0]), .bin_req_ready(phase == RESIDUAL && !transform_8x8 && request_ready),
        .bin_req_mode(residual_mode[0]), .bin_req_context(residual_context[0]), .bin_rsp_valid(!transform_8x8 && response_valid),
        .bin_rsp_ready(residual_rsp_ready[0]), .bin_rsp_value(response_bin), .bin_rsp_error(response_error),
        .block_valid(residual_valid[0]), .block_ready(phase == RESIDUAL && !transform_8x8 && block_ready),
        .block_index(i16_index), .block_coded(residual_coded[0]), .block_significant(i16_significant),
        .block_levels(i16_levels), .block_last(residual_last[0]), .block_error(residual_error[0])
    );

    avc_cabac_i8_macroblock420 intra8 (
        .clk, .rst(local_rst), .start_valid(residual_start && transform_8x8), .start_ready(residual_ready[1]),
        .luma_pattern(cbp_luma), .chroma_pattern(cbp_chroma),
        .left_available, .left_pcm(1'b0), .top_available(1'b0), .top_pcm(1'b0),
        .left_chroma_dc_coded(left_chroma_dc), .top_chroma_dc_coded('0),
        .left_chroma_ac_coded(left_chroma_ac), .top_chroma_ac_coded('0),
        .bin_req_valid(residual_req[1]), .bin_req_ready(phase == RESIDUAL && transform_8x8 && request_ready),
        .bin_req_mode(residual_mode[1]), .bin_req_context(residual_context[1]), .bin_rsp_valid(transform_8x8 && response_valid),
        .bin_rsp_ready(residual_rsp_ready[1]), .bin_rsp_value(response_bin), .bin_rsp_error(response_error),
        .block_valid(residual_valid[1]), .block_ready(phase == RESIDUAL && transform_8x8 && block_ready),
        .block_index(i8_index), .block_coded(residual_coded[1]), .block_significant(i8_significant),
        .block_levels(i8_levels), .block_last(residual_last[1]), .block_error(residual_error[1])
    );

    // Save right-edge CBFs as the current macroblock retires its coefficient blocks.
    // Each residual worker samples its previous neighbor flags when it starts.
    always_ff @(posedge clk) begin
        if (!rst && can_continue && block_valid && block_ready && !block_error) begin
            if (transform_8x8) begin
                if (block_index == 1) left_luma_ac[1:0] <= {2{block_coded}};
                if (block_index == 3) left_luma_ac[3:2] <= {2{block_coded}};
            end else begin
                case (block_index)
                    0: left_luma_dc <= block_coded;
                    6: left_luma_ac[0] <= block_coded;
                    8: left_luma_ac[1] <= block_coded;
                   14: left_luma_ac[2] <= block_coded;
                   16: left_luma_ac[3] <= block_coded;
                    default: begin end
                endcase
            end
            case (chroma_offset)
                0: left_chroma_dc[0] <= block_coded;
                1: left_chroma_dc[1] <= block_coded;
                3: left_chroma_ac[0] <= block_coded;
                5: left_chroma_ac[1] <= block_coded;
                7: left_chroma_ac[2] <= block_coded;
                9: left_chroma_ac[3] <= block_coded;
                default: begin end
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
            bits_read <= 0;
            initialized <= 0;
            done_error <= 0;
            end_of_slice <= 0;
            drained <= 0;
            left_available <= 0;
            mb_ordinal <= 0;
        end else begin
            if (context_lookup) begin
                cache <= context_bank[lookup_index[owner]];
                context_known <= initialized[lookup_index[owner]];
            end
            if (arithmetic_active && update_valid[owner]) begin
                context_bank[update_index[owner]] <= {update_state[owner], update_mps[owner]};
                initialized[update_index[owner]] <= 1;
            end
            if (bit_valid && bit_ready) bits_read <= bits_read + 1'b1;
            if (slice_complete) drained <= 1;
            if (phase != IDLE && phase < DRAIN &&
                (slice_error || (source_exhausted && bit_ready) || (rom_valid && !context_valid))) begin
                done_error <= 1;
                phase <= DRAIN;
            end else case (phase)
                IDLE: if (event_fire) begin
                    mb_address <= first_mb;
                    mb_ordinal <= 0;
                    left_available <= 0;
                    initial_qp <= slice_qpy;
                    allowed <= transform_8x8_allowed;
                    bits_read <= 0;
                    initialized <= 0;
                    drained <= 0;
                    done_error <= slice_qpy > 51;
                    end_of_slice <= 0;
                    terminal_range <= 0;
                    terminal_offset <= 0;
                    phase <= slice_qpy > 51 ? DRAIN : INIT;
                end
                INIT: if (start_done) begin
                    done_error <= start_error || !syntax_ready[0];
                    phase <= start_error || !syntax_ready[0] ? DRAIN : TYPE;
                end
                NEXT_TYPE: phase <= TYPE;
                TYPE: if (syntax_valid[0]) begin
                    done_error <= !pred_start || !syntax_ready[1];
                    phase <= pred_start && syntax_ready[1] ? PRED : DRAIN;
                end
                PRED: if (syntax_valid[1]) begin
                    done_error <= !qp_start || !syntax_ready[2];
                    phase <= qp_start && syntax_ready[2] ? QP : DRAIN;
                end
                QP: if (syntax_valid[2]) begin
                    done_error <= syntax_error[2] || !residual_ready[transform_8x8];
                    phase <= syntax_error[2] || !residual_ready[transform_8x8] ? DRAIN : HEADER;
                end
                HEADER: if (header_ready) phase <= RESIDUAL;
                RESIDUAL: if (block_valid && block_ready && block_last) begin
                    done_error <= block_error;
                    phase <= block_error ? DRAIN : TERMINATE_CMD;
                end
                TERMINATE_CMD: if (cmd_ready) phase <= TERMINATE_RSP;
                TERMINATE_RSP: if (rsp_valid) begin
                    done_error <= rsp_error;
                    end_of_slice <= rsp_bin;
                    terminal_range <= arithmetic_range;
                    terminal_offset <= arithmetic_offset;
                    if (!rsp_error && !rsp_bin && can_continue) begin
                        mb_address <= mb_address + 1'b1;
                        mb_ordinal <= mb_ordinal + 1'b1;
                        left_available <= 1;
                        left_i16 <= mb_type != 0;
                        left_transform_8x8 <= transform_8x8;
                        left_modes <= transform_8x8 ?
                            {luma_modes[63:60], luma_modes[47:44], luma_modes[31:28], luma_modes[15:12]} : 16'h2222;
                        left_chroma_mode_nonzero <= chroma_mode != 0;
                        left_qp <= qp_y;
                        left_delta_nonzero <= qp_delta != 0;
                        left_luma_pattern <= {cbp_luma[3], cbp_luma[1]};
                        left_chroma_pattern <= cbp_chroma;
                        phase <= NEXT_TYPE;
                    end else phase <= DRAIN;
                end
                DRAIN: if (slice_complete || drained) phase <= DONE;
                DONE: if (done_ready) phase <= IDLE;
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
