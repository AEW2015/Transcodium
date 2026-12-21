module pb_mb_type_replay_top (
    input  logic         clk, rst,
    input  logic         event_valid,
    output logic         event_ready,
    input  logic [63:0]  payload,
    input  logic         slice_finish,
    output logic         slice_complete, slice_error,
    output logic         start_done, start_error,
    output logic [8:0]   cod_range, cod_offset,
    output logic [7:0]   bits_read,
    output logic [5:0]   context_updates,
    input  logic [1:0]   slice_model,
    input  logic signed [6:0] slice_qpy,
    input  logic         mb_valid,
    output logic         mb_ready,
    input  logic [15:0]  mb_address,
    input  logic [3:0]   mb_slice_type,
    input  logic         update_ready,
    output logic         skip_done, skip_error,
    output logic         result_valid,
    input  logic         result_ready,
    output logic [15:0]  result_address,
    output logic         result_error, result_intra, result_subtypes,
    output logic [5:0]   result_mb_type,
    output logic [2:0]   result_parts,
    output logic [4:0]   result_part_width, result_part_height,
    output logic [2:0]   result_part_mode0, result_part_mode1,
    input  logic         sub_enable,
    output logic         sub_valid,
    input  logic         sub_ready,
    output logic [15:0]  sub_address,
    output logic         sub_error,
    output logic [15:0]  sub_types, sub_widths, sub_heights,
    output logic [11:0]  sub_counts, sub_modes
);
    logic start_valid, start_ready, bit_valid, bit_ready, bit_data;
    logic unused_data_ready, unused_exhausted, unused_rom_valid;
    logic type_active, type_mb_valid, type_mb_ready, type_result_ready;
    logic sub_active, sub_mb_valid, sub_mb_ready, want_sub;
    logic lookup_valid, skip_lookup_valid, type_lookup_valid, sub_lookup_valid, context_valid;
    logic unused_skip_context_ready, unused_type_context_ready, unused_sub_context_ready;
    logic [8:0] lookup_index, skip_lookup_index, type_lookup_index, sub_lookup_index;
    logic update_valid, update_mps, type_update_valid, type_update_mps, sub_update_valid, sub_update_mps;
    logic [8:0] update_index, type_update_index, sub_update_index;
    logic [5:0] update_state, type_update_state, sub_update_state;
    logic signed [7:0] coeff_m, coeff_n;
    logic [5:0] context_state, cmd_state, rsp_state, skip_cmd_state, type_cmd_state, sub_cmd_state, init_state;
    logic context_mps, cmd_mps, rsp_mps, skip_cmd_mps, type_cmd_mps, sub_cmd_mps, init_mps;
    logic cmd_valid, cmd_ready, rsp_valid, rsp_ready, rsp_bin, rsp_context_valid, rsp_error;
    logic skip_cmd_valid, type_cmd_valid, sub_cmd_valid, skip_rsp_ready, type_rsp_ready, sub_rsp_ready;
    logic [1:0] cmd_mode, skip_cmd_mode, type_cmd_mode, sub_cmd_mode;
    logic skip_valid, skip_ready, skipped, skip_failed, skip_context_valid, skip_mps;
    logic [15:0] skip_address;
    logic [8:0] skip_index;
    logic [5:0] skip_state;
    logic [4:0] unused_intra_type;
    logic [1:0] unused_intra16_mode, unused_i16_cbp_chroma;
    logic [3:0] unused_i16_cbp_luma;
    logic [511:0] saved_context;
    logic [6:0] context_bank [0:511];
    logic cached_valid;
    logic [6:0] cached_context;

    assign lookup_valid = sub_active ? sub_lookup_valid : type_active ? type_lookup_valid : skip_lookup_valid;
    assign lookup_index = sub_active ? sub_lookup_index : type_active ? type_lookup_index : skip_lookup_index;
    assign cmd_valid = sub_active ? sub_cmd_valid : type_active ? type_cmd_valid : skip_cmd_valid;
    assign cmd_mode = sub_active ? sub_cmd_mode : type_active ? type_cmd_mode : skip_cmd_mode;
    assign cmd_state = sub_active ? sub_cmd_state : type_active ? type_cmd_state : skip_cmd_state;
    assign cmd_mps = sub_active ? sub_cmd_mps : type_active ? type_cmd_mps : skip_cmd_mps;
    assign rsp_ready = sub_active ? sub_rsp_ready : type_active ? type_rsp_ready : skip_rsp_ready;
    assign context_state = cached_valid ? cached_context[6:1] : init_state;
    assign context_mps = cached_valid ? cached_context[0] : init_mps;
    assign skip_ready = skipped || skip_failed || type_mb_ready;
    assign type_mb_valid = skip_valid && !skipped && !skip_failed;
    assign update_valid = sub_active ? sub_update_valid && update_ready :
                          type_active ? type_update_valid && update_ready : skip_valid && skip_ready && skip_context_valid;
    assign update_index = sub_active ? sub_update_index : type_active ? type_update_index : skip_index;
    assign update_state = sub_active ? sub_update_state : type_active ? type_update_state : skip_state;
    assign update_mps = sub_active ? sub_update_mps : type_active ? type_update_mps : skip_mps;
    assign want_sub = sub_enable && result_subtypes && !result_error;
    assign type_result_ready = result_ready && (!want_sub || sub_mb_ready);
    assign sub_mb_valid = result_valid && result_ready && want_sub;

    avc_cabac_slice_feeder feeder (
        .event_prefix({80'd0, payload}), .event_prefix_bytes(5'd8), .event_cabac_start_byte(5'd0),
        .event_prefix_last(1'b1), .slice_data_valid(1'b0), .slice_data_ready(unused_data_ready),
        .slice_data(24'd0), .slice_data_count(2'd0), .slice_data_last(1'b0), .slice_data_error(1'b0),
        .source_exhausted(unused_exhausted), .*
    );
    avc_cabac_bin_decoder decoder (.*);
    avc_cabac_context_rom coeff (
        .clk, .rst, .req_valid(lookup_valid), .req_model(slice_model), .req_context({1'b0, lookup_index}),
        .rsp_valid(unused_rom_valid), .coeff_valid(context_valid), .coeff_m, .coeff_n
    );
    avc_cabac_context_init initializer (.coeff_m, .coeff_n, .slice_qpy,
        .context_state(init_state), .context_mps(init_mps));
    avc_cabac_mb_skip skip (
        .left_available(1'b0), .left_skipped(1'b0), .top_available(1'b0), .top_skipped(1'b0),
        .lookup_valid(skip_lookup_valid), .lookup_index(skip_lookup_index), .lookup_ready(1'b1),
        .context_ready(unused_skip_context_ready), .cmd_valid(skip_cmd_valid), .cmd_mode(skip_cmd_mode),
        .cmd_state(skip_cmd_state), .cmd_mps(skip_cmd_mps), .rsp_ready(skip_rsp_ready),
        .result_valid(skip_valid), .result_ready(skip_ready), .result_address(skip_address),
        .result_skipped(skipped), .result_error(skip_failed), .result_context_valid(skip_context_valid),
        .result_context_index(skip_index), .result_state(skip_state), .result_mps(skip_mps), .*
    );
    avc_cabac_pb_mb_type coded_type (
        .mb_valid(type_mb_valid), .mb_ready(type_mb_ready), .mb_address(skip_address),
        .left_available(1'b0), .left_direct(1'b0), .top_available(1'b0), .top_direct(1'b0),
        .lookup_valid(type_lookup_valid), .lookup_index(type_lookup_index), .lookup_ready(1'b1),
        .context_ready(unused_type_context_ready), .update_valid(type_update_valid), .update_index(type_update_index),
        .update_state(type_update_state), .update_mps(type_update_mps), .cmd_valid(type_cmd_valid), .cmd_mode(type_cmd_mode),
        .cmd_state(type_cmd_state), .cmd_mps(type_cmd_mps), .rsp_ready(type_rsp_ready),
        .result_intra_type(unused_intra_type), .result_intra16_mode(unused_intra16_mode),
        .result_i16_cbp_luma(unused_i16_cbp_luma), .result_i16_cbp_chroma(unused_i16_cbp_chroma),
        .result_ready(type_result_ready), .*
    );
    avc_cabac_sub_mb_type sub_macroblock (
        .mb_valid(sub_mb_valid), .mb_ready(sub_mb_ready), .mb_address(result_address), .mb_type(result_mb_type),
        .lookup_valid(sub_lookup_valid), .lookup_index(sub_lookup_index), .lookup_ready(1'b1),
        .context_ready(unused_sub_context_ready), .update_valid(sub_update_valid), .update_index(sub_update_index),
        .update_state(sub_update_state), .update_mps(sub_update_mps), .cmd_valid(sub_cmd_valid),
        .cmd_mode(sub_cmd_mode), .cmd_state(sub_cmd_state), .cmd_mps(sub_cmd_mps), .rsp_ready(sub_rsp_ready),
        .result_valid(sub_valid), .result_ready(sub_ready), .result_address(sub_address), .result_error(sub_error),
        .result_types(sub_types), .result_widths(sub_widths), .result_heights(sub_heights),
        .result_modes(sub_modes), .result_counts(sub_counts), .*
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            type_active <= 0;
            sub_active <= 0;
            skip_done <= 0;
            skip_error <= 0;
            bits_read <= 0;
            context_updates <= 0;
            saved_context <= 0;
            cached_valid <= 0;
            cached_context <= 0;
        end else begin
            if (skip_valid && skip_ready) begin
                skip_done <= 1;
                skip_error <= skipped || skip_failed;
            end
            if (type_mb_valid && type_mb_ready) type_active <= 1;
            if (result_valid && type_result_ready) type_active <= 0;
            if (sub_mb_valid && sub_mb_ready) sub_active <= 1;
            if (sub_valid && sub_ready) sub_active <= 0;
            if (bit_valid && bit_ready) bits_read <= bits_read + 1'b1;
            if (lookup_valid) begin
                cached_valid <= saved_context[lookup_index];
                cached_context <= context_bank[lookup_index];
            end
            if (update_valid) begin
                saved_context[update_index] <= 1;
                context_bank[update_index] <= {update_state, update_mps};
                context_updates <= context_updates + 1'b1;
            end
        end
    end
endmodule
