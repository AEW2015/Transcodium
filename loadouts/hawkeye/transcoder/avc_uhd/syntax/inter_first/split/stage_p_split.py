"""Attach the top-row P partition worker to the sealed native replay."""

from stage_mvd_replay import change


TOP = "sony_p_split_tb"
ENTROPY = "pb_p_split_replay_top"

PORTS = """    output logic mvd_split_8x16,
    output logic signed [15:0] right_mvd_x, right_mvd_y, right_mv_x, right_mv_y,
"""


def stage_entropy(source, work):
    text = source.read_text().replace("pb_inter_toprow_replay_top", ENTROPY, 1)
    marker = "    output logic signed [15:0] mv_x, mv_y,\n"
    text = change(text, marker, marker + PORTS)
    text = change(text, """                       result_parts == 1 && result_part_width == 16 && result_part_height == 16 &&
                       (result_part_mode0 == 1 || result_part_mode0 == 2) && mvd_in_ready;""", """                       result_part_height == 16 && result_part_mode0 == 1 && mvd_in_ready &&
                       ((result_parts == 1 && result_part_width == 16) ||
                        (result_parts == 2 && result_part_width == 8 && result_part_mode1 == 1));""")
    for axis in ("x", "y"):
        text = change(text, f"    assign mv_{axis} = mvd_{axis} + (left_available ? left_mv_{axis} : 16'sd0);\n", "")
    text = change(text, ".current_mvd_x(mvd_x), .current_mvd_y(mvd_y), .current_mv_x(mv_x), .current_mv_y(mv_y),",
                  ".current_mvd_x(mvd_split_8x16 ? right_mvd_x : mvd_x), .current_mvd_y(mvd_split_8x16 ? right_mvd_y : mvd_y),\n"
                  "        .current_mv_x(mvd_split_8x16 ? right_mv_x : mv_x), .current_mv_y(mvd_split_8x16 ? right_mv_y : mv_y),")
    text = change(text, """    avc_cabac_mvd motion_difference (
        .clk, .rst, .in_valid(mvd_start), .in_ready(mvd_in_ready), .neighbor_x_sum(left_abs_mvd_x), .neighbor_y_sum(left_abs_mvd_y),""",
                  """    avc_cabac_p_toprow_part_motion motion_difference (
        .clk, .rst, .in_valid(mvd_start), .in_ready(mvd_in_ready), .split_8x16(result_parts == 2),
        .left_available, .left_abs_mvd_x, .left_abs_mvd_y, .left_mv_x, .left_mv_y,""")
    text = change(text, ".out_valid(mvd_valid), .out_ready(mvd_ready && tail_start_ready), .mvd_x, .mvd_y, .out_error(mvd_error)",
                  ".out_valid(mvd_valid), .out_ready(mvd_ready && tail_start_ready), .out_error(mvd_error),\n"
                  "        .out_split_8x16(mvd_split_8x16), .first_mvd_x(mvd_x), .first_mvd_y(mvd_y),\n"
                  "        .first_mv_x(mv_x), .first_mv_y(mv_y), .second_mvd_x(right_mvd_x), .second_mvd_y(right_mvd_y),\n"
                  "        .second_mv_x(right_mv_x), .second_mv_y(right_mv_y)")
    target = work / f"{ENTROPY}.sv"
    target.write_text(text)
    return target


def stage_top(source, work):
    text = source.read_text().replace("sony_inter_toprow_tb", TOP, 1)
    text = text.replace("pb_inter_toprow_replay_top", ENTROPY, 1)
    marker = "    output logic signed [15:0] mv_x, mv_y,\n"
    text = change(text, marker, marker + PORTS)
    marker = "        .slice_qpy, .mb_valid, .mb_ready, .macroblock_address, .mb_slice_type, .mv_x, .mv_y,\n"
    text = change(text, marker, marker + "        .mvd_split_8x16, .right_mvd_x, .right_mvd_y, .right_mv_x, .right_mv_y,\n")
    target = work / f"{TOP}.sv"
    target.write_text(text)
    return target
