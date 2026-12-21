"""Build the original inter slice-window bench from the sealed live motion bench."""

from stage_mvd_replay import change, stage as stage_mvd_entropy


PORTS = """    input  logic         slice_data_valid,
    output logic         slice_data_ready,
    input  logic [23:0]  slice_data,
    input  logic [1:0]   slice_data_count,
    input  logic         slice_data_last,
    output logic         header_valid,
    input  logic         header_ready,
    output logic [3:0]   luma_pattern,
    output logic [1:0]   chroma_pattern,
    output logic         transform_8x8,
    output logic [5:0]   qp,
    output logic signed [6:0] qp_delta,
    output logic         block_valid,
    input  logic         block_ready,
    output logic [3:0]   block_index,
    output logic         block_coded,
    output logic [63:0]  block_significant,
    output logic [1023:0] block_levels,
    output logic         block_last,
    output logic         end_valid,
    input  logic         end_ready,
    output logic         end_of_slice, end_error,
    output logic         tail_context_commit, tail_update_mps,
    output logic [8:0]   tail_update_index,
    output logic [5:0]   tail_update_state,
"""

NETS = """    logic tail_active, tail_start_ready;
    logic tail_req_valid, tail_req_ready, tail_rsp_valid, tail_rsp_ready, tail_rsp_bin, tail_rsp_error;
    logic [1:0] tail_mode, tail_cmd_mode;
    logic [8:0] tail_context, tail_lookup_index;
    logic tail_lookup_valid, tail_cmd_valid, tail_cmd_mps, tail_cabac_rsp_ready;
    logic [5:0] tail_cmd_state;
"""

RECON_PORTS = """    input  logic [511:0] luma_weights,
    input  logic [127:0] cb_weights, cr_weights,
    input  logic signed [5:0] cb_offset, cr_offset,
    output logic         recon_valid,
    input  logic         recon_ready,
    output logic [3:0]   recon_index,
    output logic [511:0] recon_pixels,
    output logic         recon_last, recon_error,
"""

RECON = """    avc_uhd_inter_transform8_reconstruct reconstruct (
        .clk, .reset, .start_valid(accept_mvd && mvd_valid && !mvd_error && predictor_ready),
        .start_ready(recon_start_ready), .luma_weights, .cb_weights, .cr_weights, .cb_offset, .cr_offset,
        .header_valid(header_valid && header_ready), .header_ready(recon_header_ready), .qp,
        .coefficient_valid(block_valid && block_ready), .coefficient_ready(recon_coefficient_ready),
        .coefficient_index(block_index), .coefficient_levels(block_levels), .end_valid(end_valid && end_ready),
        .end_error, .end_ready(recon_end_ready), .prediction_valid(out_valid && out_ready),
        .prediction_ready(recon_prediction_ready), .prediction_plane(out_plane), .prediction_x(out_x),
        .prediction_y(out_y), .prediction_pixel(out_pixel), .prediction_last(out_last), .prediction_error(out_error),
        .out_valid(recon_valid), .out_ready(recon_ready), .out_index(recon_index), .out_pixels(recon_pixels),
        .out_last(recon_last), .out_error(recon_error)
    );
"""

TAIL = """    avc_cabac_inter_transform8_tail tail (
        .clk, .rst, .start_valid(mvd_valid && mvd_ready && !mvd_error), .start_ready(tail_start_ready),
        .slice_qp(slice_qpy[5:0]), .transform_allowed(1'b1),
        .bin_req_valid(tail_req_valid), .bin_req_ready(tail_req_ready), .bin_req_mode(tail_mode),
        .bin_req_context(tail_context), .bin_rsp_valid(tail_rsp_valid), .bin_rsp_ready(tail_rsp_ready),
        .bin_rsp_value(tail_rsp_bin), .bin_rsp_error(tail_rsp_error),
        .header_valid, .header_ready, .luma_pattern, .chroma_pattern, .transform_8x8, .qp, .qp_delta,
        .block_valid, .block_ready, .block_index, .block_coded, .block_significant, .block_levels, .block_last,
        .end_valid, .end_ready, .end_of_slice, .end_error
    );
    avc_cabac_residual_context tail_context_bridge (
        .clk, .rst, .request_valid(tail_req_valid), .request_ready(tail_req_ready), .request_mode(tail_mode),
        .request_context(tail_context), .response_valid(tail_rsp_valid), .response_ready(tail_rsp_ready),
        .response_bin(tail_rsp_bin), .response_error(tail_rsp_error),
        .lookup_valid(tail_lookup_valid), .lookup_index(tail_lookup_index), .context_valid, .context_state, .context_mps,
        .update_valid(tail_context_commit), .update_index(tail_update_index), .update_state(tail_update_state),
        .update_mps(tail_update_mps), .cmd_valid(tail_cmd_valid), .cmd_ready(tail_active && cmd_ready),
        .cmd_mode(tail_cmd_mode), .cmd_state(tail_cmd_state), .cmd_mps(tail_cmd_mps),
        .rsp_valid(tail_active && update_ready && rsp_valid), .rsp_ready(tail_cabac_rsp_ready),
        .rsp_bin, .rsp_context_valid, .rsp_state, .rsp_mps, .rsp_error
    );

"""


def stage(syntax, motion_bench, work):
    base = stage_mvd_entropy(syntax, work)
    text = base.read_text().replace("pb_first_mvd_replay_top", "pb_first_inter_tail_replay_top", 1)
    marker = "    output logic         mvd_valid, mvd_error,"
    text = change(text, marker, PORTS + marker)
    text = change(text, "    logic unused_data_ready, unused_exhausted, unused_rom_valid;",
                  NETS + "    logic unused_exhausted, unused_rom_valid;")
    text = change(text, ".event_prefix_last(1'b1), .slice_data_valid(1'b0), .slice_data_ready(unused_data_ready),\n"
                        "        .slice_data(24'd0), .slice_data_count(2'd0), .slice_data_last(1'b0),",
                  ".event_prefix_last(1'b0), .slice_data_valid, .slice_data_ready,\n"
                  "        .slice_data, .slice_data_count, .slice_data_last,")
    text = change(text, ".out_ready(mvd_ready)", ".out_ready(mvd_ready && tail_start_ready)")
    for port in ("lookup_valid", "lookup_index", "cmd_valid", "cmd_mode", "cmd_state", "cmd_mps",
                 "rsp_ready", "update_valid", "update_index", "update_state", "update_mps"):
        signal = {
            "rsp_ready": "tail_cabac_rsp_ready && update_ready",
            "update_valid": "tail_context_commit",
        }.get(port, "tail_" + port)
        text = change(text, f"assign {port} = mvd_active ?", f"assign {port} = tail_active ? {signal} : mvd_active ?")
    marker = "    always_ff @(posedge clk) begin"
    text = change(text, marker, TAIL + marker)
    text = change(text, "            mvd_active <= 0;", "            mvd_active <= 0;\n            tail_active <= 0;")
    text = change(text, "            if (mvd_valid && mvd_ready) mvd_active <= 0;",
                  "            if (mvd_valid && mvd_ready && tail_start_ready) begin\n"
                  "                mvd_active <= 0;\n"
                  "                tail_active <= !mvd_error;\n"
                  "            end\n"
                  "            if (end_valid && end_ready) tail_active <= 0;")
    text = change(text, "    output logic [5:0]   context_updates,", "    output logic [15:0]  context_updates,")
    entropy = work / "pb_first_inter_tail_replay_top.sv"
    entropy.write_text(text)

    text = motion_bench.read_text().replace("sony_first_mvd_motion_tb", "sony_first_inter_tail_tb")
    text = text.replace("pb_first_mvd_replay_top", "pb_first_inter_tail_replay_top")
    marker = "    output logic fetch_valid,"
    text = change(text, marker, PORTS + RECON_PORTS + marker)
    text = change(text, "    output logic [5:0] context_updates,", "    output logic [15:0] context_updates,")
    text = change(text, "    logic predictor_ready;", """    logic predictor_ready, recon_start_ready;
    logic recon_header_ready, recon_coefficient_ready, recon_end_ready, recon_prediction_ready;""")
    marker = "        .mvd_valid, .mvd_ready(accept_mvd && predictor_ready), .mvd_error, .mvd_x, .mvd_y,"
    text = change(text, marker, """        .slice_data_valid, .slice_data_ready, .slice_data, .slice_data_count, .slice_data_last,
        .header_valid, .header_ready(header_ready && recon_header_ready),
        .luma_pattern, .chroma_pattern, .transform_8x8, .qp, .qp_delta,
        .block_valid, .block_ready(block_ready && recon_coefficient_ready),
        .block_index, .block_coded, .block_significant, .block_levels, .block_last,
        .end_valid, .end_ready(end_ready && recon_end_ready), .end_of_slice, .end_error,
        .tail_context_commit, .tail_update_mps, .tail_update_index, .tail_update_state,
""" + marker.replace("&& predictor_ready)", "&& predictor_ready && recon_start_ready)"))
    text = change(text, ".start_valid(accept_mvd && mvd_valid && !mvd_error),",
                  ".start_valid(accept_mvd && mvd_valid && !mvd_error && recon_start_ready),")
    text = change(text, ".out_valid, .out_ready, .out_plane,",
                  ".out_valid, .out_ready(out_ready && recon_prediction_ready), .out_plane,")
    text = change(text, "endmodule", RECON + "endmodule")
    outer = work / "sony_first_inter_tail_tb.sv"
    outer.write_text(text)
    return entropy, outer
