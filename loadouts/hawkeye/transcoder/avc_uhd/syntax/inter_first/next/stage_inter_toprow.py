"""Advance the verified inter decoder through consecutive original macroblocks."""

from stage_mvd_replay import change


TOP = "sony_inter_toprow_tb"
ENTROPY_TOP = "pb_inter_toprow_replay_top"
TAIL_TOP = "avc_cabac_toprow_inter_tail"

PORTS = """    output logic [15:0] macroblock_address,
    output logic signed [15:0] mv_x, mv_y,
    output logic        skip_commit, skip_bin, skip_update_mps,
    output logic [8:0]  skip_update_index,
    output logic [5:0]  skip_update_state,
"""

STATE = """    logic actual_mb_ready, dispatch_enabled;
    logic left_available, left_qp_delta_nonzero, left_transform_8x8;
    logic [1:0] left_luma_right_edge, left_chroma_pattern, left_chroma_dc_coded;
    logic [3:0] left_chroma_ac_coded;
    logic [5:0] left_qp;
    logic [7:0] left_abs_mvd_x, left_abs_mvd_y;
    logic signed [15:0] left_mv_x, left_mv_y;

    assign dispatch_enabled = !type_active && !mvd_active && !tail_active && !sub_active;
    assign mb_ready = actual_mb_ready && dispatch_enabled;
    assign mv_x = mvd_x + (left_available ? left_mv_x : 16'sd0);
    assign mv_y = mvd_y + (left_available ? left_mv_y : 16'sd0);
    assign skip_commit = skip_valid && skip_ready && skip_context_valid;
    assign skip_bin = skipped;
    assign {skip_update_index, skip_update_state, skip_update_mps} = {skip_index, skip_state, skip_mps};

    avc_uhd_toprow_inter_state left_neighbor (
        .clk, .reset(rst), .new_slice(event_valid && event_ready), .begin_mb(mb_valid && mb_ready),
        .motion_valid(mvd_valid && mvd_ready && tail_start_ready && !mvd_error),
        .current_mvd_x(mvd_x), .current_mvd_y(mvd_y), .current_mv_x(mv_x), .current_mv_y(mv_y),
        .header_valid(header_valid && header_ready), .luma_right_edge({luma_pattern[3], luma_pattern[1]}), .chroma_pattern, .qp,
        .qp_delta_nonzero(qp_delta != 0), .transform_8x8,
        .coefficient_valid(block_valid && block_ready), .coefficient_index(block_index), .coefficient_coded(block_coded),
        .retire_valid(end_valid && end_ready), .retire_end_of_slice(end_of_slice), .retire_error(end_error),
        .mb_address(macroblock_address), .left_available, .left_luma_right_edge, .left_chroma_pattern,
        .left_chroma_dc_coded, .left_chroma_ac_coded, .left_qp, .left_qp_delta_nonzero, .left_transform_8x8,
        .left_abs_mvd_x, .left_abs_mvd_y, .left_mv_x, .left_mv_y
    );

"""


def stage_tail(source, work):
    text = source.read_text().replace("avc_cabac_inter_transform8_tail", TAIL_TOP, 1)
    marker = "    input logic transform_allowed,\n"
    text = change(text, marker, marker + """    input logic left_available, left_transform_8x8, left_qp_delta_nonzero,
    input logic [1:0] left_luma_right_edge, left_chroma_pattern, left_chroma_dc_coded,
    input logic [3:0] left_chroma_ac_coded,
""")
    for original, replacement in (
        (".left_available(1'b0)", ".left_available"),
        (".left_luma_right_edge('0)", ".left_luma_right_edge"),
        (".left_chroma_pattern('0)", ".left_chroma_pattern"),
        (".left_transform_8x8(1'b0)", ".left_transform_8x8"),
        (".previous_delta_nonzero(1'b0)", ".previous_delta_nonzero(left_qp_delta_nonzero)"),
        (".left_chroma_dc_coded('0)", ".left_chroma_dc_coded"),
        (".left_chroma_ac_coded('0)", ".left_chroma_ac_coded"),
    ):
        text = change(text, original, replacement)
    target = work / f"{TAIL_TOP}.sv"
    target.write_text(text)
    return target


def stage_entropy(source, work):
    text = source.read_text().replace("pb_first_inter_tail_replay_top", ENTROPY_TOP, 1)
    text = change(text, "    input  logic [15:0]  mb_address,\n", PORTS)
    text = change(text, "output logic [7:0]   bits_read", "output logic [15:0]  bits_read")
    text = change(text, "    assign lookup_valid =", STATE + "    assign lookup_valid =")
    text = change(text, "assign skip_ready = skipped || skip_failed || type_mb_ready;",
                  "assign skip_ready = update_ready && (skipped || skip_failed || type_mb_ready);")
    text = change(text, "assign type_mb_valid = skip_valid && !skipped && !skip_failed;",
                  "assign type_mb_valid = skip_valid && !skipped && !skip_failed && update_ready;")
    text = change(text, ".left_available(1'b0), .left_skipped(1'b0),",
                  ".mb_valid(mb_valid && dispatch_enabled), .mb_ready(actual_mb_ready), .mb_address(macroblock_address),\n"
                  "        .left_available, .left_skipped(1'b0),")
    text = change(text, ".left_available(1'b0), .left_direct(1'b0),", ".left_available, .left_direct(1'b0),")
    text = change(text, ".neighbor_x_sum('0), .neighbor_y_sum('0),", ".neighbor_x_sum(left_abs_mvd_x), .neighbor_y_sum(left_abs_mvd_y),")
    text = change(text, "avc_cabac_inter_transform8_tail tail", f"{TAIL_TOP} tail")
    text = change(text, ".slice_qp(slice_qpy[5:0]), .transform_allowed(1'b1),",
                  ".slice_qp(left_available ? left_qp : slice_qpy[5:0]), .transform_allowed(1'b1),\n"
                  "        .left_available, .left_transform_8x8, .left_qp_delta_nonzero,\n"
                  "        .left_luma_right_edge, .left_chroma_pattern, .left_chroma_dc_coded, .left_chroma_ac_coded,")
    target = work / f"{ENTROPY_TOP}.sv"
    target.write_text(text)
    return target


def stage_top(source, work):
    text = source.read_text().replace("sony_first_inter_tail_tb", TOP, 1)
    text = text.replace("pb_first_inter_tail_replay_top", ENTROPY_TOP, 1)
    marker = "    output logic signed [15:0] mvd_x, mvd_y,\n"
    text = change(text, marker, marker + PORTS)
    text = change(text, "output logic [7:0] bits_read", "output logic [15:0] bits_read")
    text = change(text, ".slice_qpy, .mb_valid, .mb_ready, .mb_address(16'd0), .mb_slice_type,",
                  ".slice_qpy, .mb_valid, .mb_ready, .macroblock_address, .mb_slice_type, .mv_x, .mv_y,\n"
                  "        .skip_commit, .skip_bin, .skip_update_mps, .skip_update_index, .skip_update_state,")
    text = change(text, ".origin_x(12'd0), .origin_y(12'd0), .mv_x_qpel(mvd_x), .mv_y_qpel(mvd_y),",
                  ".origin_x({macroblock_address[7:0], 4'b0}), .origin_y(12'd0), .mv_x_qpel(mv_x), .mv_y_qpel(mv_y),")
    target = work / f"{TOP}.sv"
    target.write_text(text)
    return target
