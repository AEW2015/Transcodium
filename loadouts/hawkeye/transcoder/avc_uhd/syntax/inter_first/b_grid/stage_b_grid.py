"""Join B_8x8 syntax and motion to the sealed rectangular replay."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / directory) for directory in ("b_rect", "full_row", "mvd")]
from stage_b_rect import change
from stage_full_p_row import MVD_PORTS, PREDICTOR, stage_predictor


TOP = "sony_b_grid_tb"
ENTROPY = "pb_b_grid_replay_top"
MOTION = "avc_cabac_b_l1_grid_motion"
NEW_PORTS = "    output logic motion_split_8x8,\n" + MVD_PORTS
SUB_PORTS = """    output logic sub_context_commit,
    output logic [8:0] sub_context_index,
"""
GRID_PORTS = """        .motion_split_8x8, .third_mvd_x, .third_mvd_y, .third_mv_x, .third_mv_y,
        .fourth_mvd_x, .fourth_mvd_y, .fourth_mv_x, .fourth_mv_y,
"""


def stage_entropy(source, work):
    text = change(source.read_text(), "module pb_b_rect_replay_top (", f"module {ENTROPY} (")
    text = change(text, "    output logic motion_split_16x8, motion_split_8x16,\n",
                  "    output logic motion_split_16x8, motion_split_8x16,\n" + NEW_PORTS)
    text = change(text, "    output logic [11:0]  sub_counts, sub_modes,\n",
                  "    output logic [11:0]  sub_counts, sub_modes,\n" + SUB_PORTS)
    text = change(text, "    assign mvd_start = result_valid",
                  """    logic coded_split_8x8, grid_start, rectangular_start, sub_retire, grid_supported;
    assign sub_context_commit = sub_active && sub_update_valid && update_ready;
    assign sub_context_index = sub_update_index;
    assign sub_retire = sub_valid && sub_ready && mvd_in_ready;
    assign grid_supported = !sub_error && single_active_l1 && unweighted && sub_types == 16'h2222 &&
                            sub_widths == 16'h8888 && sub_heights == 16'h8888 &&
                            sub_counts == 12'h249 && sub_modes == 12'h492;
    assign grid_start = sub_retire && grid_supported;
    assign mvd_start = rectangular_start || grid_start;
    assign motion_split_8x8 = !motion_inferred && coded_split_8x8;
    assign rectangular_start = result_valid""")
    text = change(text, "if (sub_valid && sub_ready) sub_active <= 0;", "if (sub_retire) sub_active <= 0;")
    text = change(text, ".result_ready(sub_ready),", ".result_ready(sub_ready && mvd_in_ready),")
    text = change(text, "(motion_split_16x8 || motion_split_8x16) ?",
                  "(motion_split_16x8 || motion_split_8x16 || motion_split_8x8) ?")
    text = change(text, "avc_cabac_b_l1_row_motion motion_difference", f"{MOTION} motion_difference")
    text = change(text, ".split_16x8(result_parts == 2 && result_part_height == 8), .left_available,",
                  ".split_16x8(result_parts == 2 && result_part_height == 8), .split_8x8(grid_start), .left_available,")
    marker = "    logic signed [15:0] coded_second_mv_x, coded_second_mv_y;"
    text = change(text, marker, marker + """
    logic signed [15:0] coded_third_mvd_x, coded_third_mvd_y, coded_third_mv_x, coded_third_mv_y;
    logic signed [15:0] coded_fourth_mvd_x, coded_fourth_mvd_y, coded_fourth_mv_x, coded_fourth_mv_y;
    assign {third_mvd_x, third_mvd_y, third_mv_x, third_mv_y} = motion_split_8x8 ?
           {coded_third_mvd_x, coded_third_mvd_y, coded_third_mv_x, coded_third_mv_y} : '0;
    assign {fourth_mvd_x, fourth_mvd_y, fourth_mv_x, fourth_mv_y} = motion_split_8x8 ?
           {coded_fourth_mvd_x, coded_fourth_mvd_y, coded_fourth_mv_x, coded_fourth_mv_y} : '0;""")
    text = change(text, ".second_mv_x(coded_second_mv_x), .second_mv_y(coded_second_mv_y)",
                  """.second_mv_x(coded_second_mv_x), .second_mv_y(coded_second_mv_y),
        .out_split_8x8(coded_split_8x8),
        .third_mvd_x(coded_third_mvd_x), .third_mvd_y(coded_third_mvd_y),
        .third_mv_x(coded_third_mv_x), .third_mv_y(coded_third_mv_y),
        .fourth_mvd_x(coded_fourth_mvd_x), .fourth_mvd_y(coded_fourth_mvd_y),
        .fourth_mv_x(coded_fourth_mv_x), .fourth_mv_y(coded_fourth_mv_y)""")
    path = work / f"{ENTROPY}.sv"
    path.write_text(text)
    return path


def stage_top(source, work):
    text = change(source.read_text(), "module sony_b_rect_tb (", f"module {TOP} (")
    text = change(text, "    output logic motion_split_16x8, motion_split_8x16,\n",
                  "    output logic motion_split_16x8, motion_split_8x16,\n" + NEW_PORTS)
    text = change(text, "    output logic [5:0] result_mb_type,\n", """    output logic [5:0] result_mb_type,
    output logic sub_valid, sub_error,
    output logic [15:0] sub_types, sub_widths, sub_heights,
    output logic [11:0] sub_modes, sub_counts,
""" + SUB_PORTS)
    text = change(text, "pb_b_rect_replay_top entropy", f"{ENTROPY} entropy")
    text = change(text, "        .skip_commit, .skip_bin,", GRID_PORTS + "        .skip_commit, .skip_bin,")
    text = change(text, """        .result_part_mode1(), .sub_enable(1'b0), .sub_valid(), .sub_ready(1'b0), .sub_address(), .sub_error(),
        .sub_types(), .sub_widths(), .sub_heights(), .sub_counts(), .sub_modes(),""",
                  """        .result_part_mode1(), .sub_enable(1'b1), .sub_valid, .sub_ready(1'b1), .sub_address(), .sub_error,
        .sub_types, .sub_widths, .sub_heights, .sub_counts, .sub_modes, .sub_context_commit, .sub_context_index,""")
    text = change(text, "avc_uhd_inter_p_row_predict predictor", f"{PREDICTOR} predictor")
    text = change(text, "        .split_8x16(motion_split_8x16),", """        .split_8x8(motion_split_8x8), .third_mv_x, .third_mv_y, .fourth_mv_x, .fourth_mv_y,
        .split_8x16(motion_split_8x16),""")
    path = work / f"{TOP}.sv"
    path.write_text(text)
    return path


def stage_driver(source, work, last_x):
    text = source.read_text().replace("Vsony_b_rect_tb", f"V{TOP}")
    text = change(text, "constexpr unsigned last_macroblock = 29;", f"constexpr unsigned last_macroblock = {last_x};")
    text = change(text, "    bool split_16x8, split_8x16;", """    bool split_16x8, split_8x16, split_8x8, left_transform;
    std::array<int, 4> third{}, fourth{};""")
    text = change(text, "    check(bool(input), \"incomplete native inter syntax or reconstruction reference\");",
                  """    input >> test_case.split_8x8 >> test_case.left_transform;
    for (auto* part : {&test_case.third, &test_case.fourth})
        for (auto& item : *part) input >> item;
    check(bool(input), "incomplete native inter syntax or reconstruction reference");""")
    text = change(text, """    const int mv_x = second ? sample.second_mv_x : sample.mv_x;
    const int mv_y = second ? sample.second_mv_y : sample.mv_y;""",
                  """    const bool right = x >= mb_size / 2;
    const bool bottom = y >= mb_size / 2;
    const unsigned part = sample.split_8x8 ? 2 * bottom + right : second;
    const std::array<int, 4> horizontal{sample.mv_x, sample.second_mv_x, sample.third[2], sample.fourth[2]};
    const std::array<int, 4> vertical{sample.mv_y, sample.second_mv_y, sample.third[3], sample.fourth[3]};
    const int mv_x = horizontal[part], mv_y = vertical[part];""")
    text = change(text, "        unsigned commit = 0;",
                  "        unsigned commit = 0, sub_commits = 0;\n        bool sub_seen = false;")
    text = change(text, "            if (dut.mvd_context_commit) {", """            if (dut.sub_context_commit) {
                constexpr std::array<unsigned, 3> contexts{36, 37, 39};
                check(sample.split_8x8 && sub_commits < 12 &&
                      dut.sub_context_index == contexts[sub_commits % contexts.size()], "B subtype context order differs");
                ++sub_commits;
            }
            if (dut.sub_valid) {
                check(!sub_seen && sample.split_8x8 && !dut.sub_error && dut.sub_types == 0x2222 &&
                      dut.sub_widths == 0x8888 && dut.sub_heights == 0x8888 &&
                      dut.sub_modes == 0x492 && dut.sub_counts == 0x249, "B_L1_8x8 geometry differs");
                sub_seen = true;
            }
            if (dut.mvd_context_commit) {""")
    text = change(text, "        auto matches_second = [this, &sample]() {",
                  """        check(sub_seen == sample.split_8x8 && sub_commits == (sample.split_8x8 ? 12u : 0u),
              "B subtype retirement differs");
        auto matches_partitions = [this, &sample]() {""")
    text = change(text, "int16_t(dut.second_mv_y) == sample.second_mv_y;",
                  """int16_t(dut.second_mv_y) == sample.second_mv_y && dut.motion_split_8x8 == sample.split_8x8 &&
                   std::array<int, 4>{int16_t(dut.third_mvd_x), int16_t(dut.third_mvd_y),
                                      int16_t(dut.third_mv_x), int16_t(dut.third_mv_y)} == sample.third &&
                   std::array<int, 4>{int16_t(dut.fourth_mvd_x), int16_t(dut.fourth_mvd_y),
                                      int16_t(dut.fourth_mv_x), int16_t(dut.fourth_mv_y)} == sample.fourth;""")
    text = text.replace("matches_second()", "matches_partitions()")
    text = text.replace("sample.mvd_updates.size() + sample.skip_and_type_commits",
                        "sample.mvd_updates.size() + sample.skip_and_type_commits + (sample.split_8x8 ? 12 : 0)")
    text = change(text, "dut.tail_update_index == 399 + (sample.x != 0)",
                  "dut.tail_update_index == 399 + sample.left_transform")
    text = change(text, "                check(transform_seen && !header_seen && cabac() == sample.qp_state &&",
                  """                check(cbp_seen && transform_seen == bool(sample.cbp & 15) && !header_seen &&
                      cabac() == sample.qp_state &&""")
    path = work / f"{TOP}.cpp"
    path.write_text(text)
    return path
