"""Extend the sealed P replay to mixed rectangular partitions and a row window."""

from stage_mvd_replay import change


TOP = "sony_p_row_tb"
ENTROPY = "pb_p_row_replay_top"
PREDICTOR = "avc_uhd_inter_p_row_predict"


def stage_entropy(source, work):
    text = source.read_text().replace("pb_p_split_replay_top", ENTROPY, 1)
    text = change(text, "    output logic mvd_split_8x16,", "    output logic mvd_split_8x16, mvd_split_16x8,")
    text = change(text, """                       result_part_height == 16 && result_part_mode0 == 1 && mvd_in_ready &&
                       ((result_parts == 1 && result_part_width == 16) ||
                        (result_parts == 2 && result_part_width == 8 && result_part_mode1 == 1));""", """                       result_part_mode0 == 1 && mvd_in_ready &&
                       ((result_parts == 1 && result_part_width == 16 && result_part_height == 16) ||
                        (result_parts == 2 && result_part_mode1 == 1 &&
                         ((result_part_width == 8 && result_part_height == 16) ||
                          (result_part_width == 16 && result_part_height == 8))));""")
    text = change(text, "    logic [7:0] left_abs_mvd_x, left_abs_mvd_y;\n    logic signed [15:0] left_mv_x, left_mv_y;\n", "")
    text = change(text, """        .motion_valid(mvd_valid && mvd_ready && tail_start_ready && !mvd_error),
        .current_mvd_x(mvd_split_8x16 ? right_mvd_x : mvd_x), .current_mvd_y(mvd_split_8x16 ? right_mvd_y : mvd_y),
        .current_mv_x(mvd_split_8x16 ? right_mv_x : mv_x), .current_mv_y(mvd_split_8x16 ? right_mv_y : mv_y),""",
                  "        .motion_valid(1'b0), .current_mvd_x('0), .current_mvd_y('0), .current_mv_x('0), .current_mv_y('0),")
    text = change(text, "        .left_abs_mvd_x, .left_abs_mvd_y, .left_mv_x, .left_mv_y\n",
                  "        .left_abs_mvd_x(), .left_abs_mvd_y(), .left_mv_x(), .left_mv_y()\n")
    text = change(text, """    avc_cabac_p_toprow_part_motion motion_difference (
        .clk, .rst, .in_valid(mvd_start), .in_ready(mvd_in_ready), .split_8x16(result_parts == 2),
        .left_available, .left_abs_mvd_x, .left_abs_mvd_y, .left_mv_x, .left_mv_y,""",
                  """    avc_cabac_p_row_motion motion_difference (
        .clk, .rst, .new_slice(event_valid && event_ready),
        .commit_macroblock(end_valid && end_ready && !end_error && !end_of_slice),
        .in_valid(mvd_start), .in_ready(mvd_in_ready),
        .split_8x16(result_parts == 2 && result_part_width == 8),
        .split_16x8(result_parts == 2 && result_part_height == 8), .left_available,""")
    text = change(text, ".out_split_8x16(mvd_split_8x16),", ".out_split_8x16(mvd_split_8x16), .out_split_16x8(mvd_split_16x8),")
    target = work / f"{ENTROPY}.sv"
    target.write_text(text)
    return target


def stage_predictor(source, work):
    text = source.read_text().replace("avc_uhd_inter_partition_qpel_predict", PREDICTOR, 1)
    text = change(text, "    input  logic split_8x16,", "    input  logic split_8x16, split_16x8,")
    text = change(text, "logic saved_split, luma, right,", "logic saved_split, split_horizontal, luma, second_partition,")
    text = change(text, "    assign right = saved_split && (luma ? out_x[3] : out_x[2]);", """    assign second_partition = saved_split && (split_horizontal ? (luma ? out_y[3] : out_y[2]) :
                                                               (luma ? out_x[3] : out_x[2]));""")
    text = text.replace("= right ? right_mv_", "= second_partition ? right_mv_")
    text = change(text, "{saved_x, saved_y, saved_split} <= {origin_x, origin_y, split_8x16};",
                  "{saved_x, saved_y, saved_split, split_horizontal} <= {origin_x, origin_y, split_8x16 || split_16x8, split_16x8};")
    target = work / f"{PREDICTOR}.sv"
    target.write_text(text)
    return target


def stage_top(source, work):
    text = source.read_text().replace("sony_p_qpel_tb", TOP, 1)
    text = text.replace("pb_p_split_replay_top", ENTROPY, 1).replace("avc_uhd_inter_partition_qpel_predict", PREDICTOR, 1)
    text = change(text, "    output logic mvd_split_8x16,", "    output logic mvd_split_8x16, mvd_split_16x8,")
    text = change(text, "        .mvd_split_8x16, .right_mvd_x,", "        .mvd_split_8x16, .mvd_split_16x8, .right_mvd_x,")
    text = change(text, ".split_8x16(mvd_split_8x16),", ".split_8x16(mvd_split_8x16), .split_16x8(mvd_split_16x8),")
    target = work / f"{TOP}.sv"
    target.write_text(text)
    return target


def stage_driver(source, work):
    text = source.read_text().replace("Vsony_p_qpel_tb", f"V{TOP}")
    marker = "    int right_dx, right_dy, right_mv_x, right_mv_y;"
    text = change(text, marker, marker + "\n    unsigned cbp_context, transform_context;\n    bool window_end;")
    marker = "    input >> test_case.right_dx >> test_case.right_dy >> test_case.right_mv_x >> test_case.right_mv_y;\n"
    text = change(text, marker, marker + "    input >> test_case.cbp_context >> test_case.transform_context >> test_case.window_end;\n")
    text = change(text, "tail_bytes < 64", "tail_bytes < 8192")
    text = change(text, "check(sample.x <= 2 && source_data == sample.tail", "check(sample.x < 240 && source_data == sample.tail")
    text = change(text, "    const bool right = sample.x == 2 && x >= mb_size / 2;",
                  "    const bool right = (sample.mb_type == 2 && x >= mb_size / 2) || (sample.mb_type == 1 && y >= mb_size / 2);")
    text = change(text, "return dut.mvd_split_8x16 == (sample.x == 2) && int16_t(dut.right_mvd_x) == sample.right_dx &&",
                  "return dut.mvd_split_8x16 == (sample.mb_type == 2) && dut.mvd_split_16x8 == (sample.mb_type == 1) &&\n"
                  "                   int16_t(dut.right_mvd_x) == sample.right_dx &&")
    text = text.replace("sample.x == 2 &&", "sample.window_end &&").replace("sample.x != 2 ||", "!sample.window_end ||")
    text = change(text, "dut.tail_update_index == (sample.cbp >> 4 ? 81 : 77)", "dut.tail_update_index == sample.cbp_context")
    text = change(text, "dut.tail_update_index == 399 + (sample.x != 0)", "dut.tail_update_index == sample.transform_context")
    text = change(text, "check(transform_seen && !header_seen && cabac() == sample.qp_state &&",
                  "check(cbp_seen && transform_seen == bool(sample.cbp & 15) && !header_seen && cabac() == sample.qp_state &&")
    target = work / f"{TOP}.cpp"
    target.write_text(text)
    return target
