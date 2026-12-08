"""Compose existing top-row CABAC, dual-edge motion and quarter-pel RTL for L1 B partitions."""

from pathlib import Path
import runpy
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "b_next"))
import test_sony_b_run as prior
from stage_mvd_replay import change


ROW = HERE.parent / "row"
ROW_MOTION = ROW / "avc_cabac_p_row_motion.sv"
ROW_PROOF = ROW / "sony-p-row-rectangular-reconstruction.json"
TOP = "sony_b_split_tb"
ENTROPY = "pb_b_split_replay_top"
MOTION = "avc_cabac_b_l1_row_motion"
PREDICTOR = "avc_uhd_inter_p_row_predict"
PORTS = """    output logic motion_split_16x8,
    output logic signed [15:0] second_mvd_x, second_mvd_y, second_mv_x, second_mv_y,
"""


def stage_motion(work):
    text = change(ROW_MOTION.read_text(), "module avc_cabac_p_row_motion (", f"module {MOTION} (")
    text = change(text, "new_slice, commit_macroblock,", "new_slice, commit_macroblock, commit_direct,")
    text = change(text, "    output logic out_valid,", "    output logic signed [15:0] left_top_mv_x, left_top_mv_y,\n"
                                                      "    output logic out_valid,")
    text = change(text, "    assign out_valid = !rst && phase == OUTPUT;", """    assign out_valid = !rst && phase == OUTPUT;
    assign {left_top_mv_x, left_top_mv_y} = {edge_mv_x[0], edge_mv_y[0]};""")
    text = change(text, "                    if (out_split_8x16 || (out_split_16x8 && row == 1)) begin",
                  """                    // Spatial Direct inherits A at the top-left of the macroblock.
                    // It uses no MVD syntax and publishes that same motion on both edges.
                    if (commit_direct) begin
                        {edge_abs_x[row], edge_abs_y[row]} <= '0;
                        {edge_mv_x[row], edge_mv_y[row]} <= {edge_mv_x[0], edge_mv_y[0]};
                    end else if (out_split_8x16 || (out_split_16x8 && row == 1)) begin""")
    path = work / f"{MOTION}.sv"
    path.write_text(text)
    return path


def stage_entropy(source, work):
    text = change(source.read_text(), "module pb_b_direct_replay_top (", f"module {ENTROPY} (")
    marker = "    output logic signed [15:0] mv_x, mv_y,\n"
    text = change(text, marker, marker + PORTS)
    text = change(text, """                       result_parts == 1 && result_part_width == 16 && result_part_height == 16 &&
                       result_part_mode0 == 2 && single_active_l1 && unweighted && mvd_in_ready;""",
                  """                       result_part_width == 16 && result_part_mode0 == 2 && single_active_l1 && unweighted &&
                       ((result_parts == 1 && result_part_height == 16) ||
                        (result_parts == 2 && result_part_height == 8 && result_part_mode1 == 2)) && mvd_in_ready;""")
    text = change(text, "    logic [7:0] left_abs_mvd_x, left_abs_mvd_y;\n", "")
    text = change(text, "    logic [15:0] direct_reference;", """    logic [15:0] direct_reference;
    logic coded_split_16x8, retired_motion_inferred;
    logic signed [15:0] coded_mv_x, coded_mv_y, coded_second_mvd_x, coded_second_mvd_y;
    logic signed [15:0] coded_second_mv_x, coded_second_mv_y;

    // The syntax result can drain before reconstruction commits both edges.
    always_ff @(posedge clk) begin
        if (rst || (event_valid && event_ready)) retired_motion_inferred <= 0;
        else if (motion_accepted) retired_motion_inferred <= motion_inferred;
    end

    assign motion_split_16x8 = !motion_inferred && coded_split_16x8;
    assign {second_mvd_x, second_mvd_y, second_mv_x, second_mv_y} = motion_split_16x8 ?
           {coded_second_mvd_x, coded_second_mvd_y, coded_second_mv_x, coded_second_mv_y} : '0;""")
    for axis in ("x", "y"):
        text = change(text, f"    assign mv_{axis} = motion_inferred ? direct_mv_{axis} : "
                            f"coded_mvd_{axis} + (left_available ? left_mv_{axis} : 16'sd0);",
                      f"    assign mv_{axis} = motion_inferred ? direct_mv_{axis} : coded_mv_{axis};")
    text = change(text, """        .motion_valid(mvd_valid && mvd_ready && tail_start_ready && !mvd_error),
        .current_mvd_x(mvd_x), .current_mvd_y(mvd_y), .current_mv_x(mv_x), .current_mv_y(mv_y),""",
                  "        .motion_valid(1'b0), .current_mvd_x('0), .current_mvd_y('0), .current_mv_x('0), .current_mv_y('0),")
    text = change(text, "        .left_abs_mvd_x, .left_abs_mvd_y, .left_mv_x, .left_mv_y\n",
                  "        .left_abs_mvd_x(), .left_abs_mvd_y(), .left_mv_x(), .left_mv_y()\n")
    text = change(text, """    avc_cabac_mvd motion_difference (
        .clk, .rst, .in_valid(mvd_start), .in_ready(mvd_in_ready), .neighbor_x_sum(left_abs_mvd_x), .neighbor_y_sum(left_abs_mvd_y),""",
                  f"""    {MOTION} motion_difference (
        .clk, .rst, .new_slice(event_valid && event_ready), .in_valid(mvd_start), .in_ready(mvd_in_ready),
        .commit_macroblock(end_valid && end_ready && !end_error && !end_of_slice),
        .commit_direct(retired_motion_inferred), .split_8x16(1'b0), .split_16x8(result_parts == 2), .left_available,
        .left_top_mv_x(left_mv_x), .left_top_mv_y(left_mv_y),""")
    text = change(text, "        .mvd_x(coded_mvd_x), .mvd_y(coded_mvd_y), .out_error(coded_mvd_error)",
                  """        .out_error(coded_mvd_error), .out_split_8x16(), .out_split_16x8(coded_split_16x8),
        .first_mvd_x(coded_mvd_x), .first_mvd_y(coded_mvd_y), .first_mv_x(coded_mv_x), .first_mv_y(coded_mv_y),
        .second_mvd_x(coded_second_mvd_x), .second_mvd_y(coded_second_mvd_y),
        .second_mv_x(coded_second_mv_x), .second_mv_y(coded_second_mv_y)""")
    path = work / f"{ENTROPY}.sv"
    path.write_text(text)
    return path


def stage_predictor(work):
    return runpy.run_path(str(ROW / "stage_p_row.py"))["stage_predictor"](prior.QPEL_SOURCE, work)


def stage_top(source, work):
    text = change(source.read_text(), "module sony_b_direct_tb (", f"module {TOP} (")
    marker = "    output logic signed [15:0] mv_x, mv_y,\n"
    text = change(text, marker, marker + PORTS)
    text = change(text, "pb_b_direct_replay_top entropy", f"{ENTROPY} entropy")
    text = change(text, ".single_active_l1, .colocated_intra, .motion_inferred, .motion_reference,",
                  ".single_active_l1, .colocated_intra, .motion_inferred, .motion_reference,\n"
                  "        .motion_split_16x8, .second_mvd_x, .second_mvd_y, .second_mv_x, .second_mv_y,")
    text = change(text, "avc_uhd_inter_partition_qpel_predict predictor", f"{PREDICTOR} predictor")
    text = change(text, ".split_8x16(1'b0), .right_mv_x_qpel(16'sd0), .right_mv_y_qpel(16'sd0),",
                  ".split_8x16(1'b0), .split_16x8(motion_split_16x8), .right_mv_x_qpel(second_mv_x), .right_mv_y_qpel(second_mv_y),")
    path = work / f"{TOP}.sv"
    path.write_text(text)
    return path


def stage_driver(source, work, last_x):
    text = source.read_text().replace("Vsony_b_direct_tb", f"V{TOP}")
    text = change(text, "constexpr unsigned last_macroblock = 8;", f"constexpr unsigned last_macroblock = {last_x};")
    marker = "    int mvd_dx, mvd_dy;"
    text = change(text, marker, marker + "\n    bool split_16x8;\n    int bottom_dx, bottom_dy, bottom_mv_x, bottom_mv_y;")
    middle = "          >> test_case.direct_8x8_inference >> test_case.unweighted >> test_case.single_active_l1 >> test_case.colocated_intra;\n"
    text = change(text, middle, middle + "    input >> test_case.split_16x8 >> test_case.bottom_dx >> test_case.bottom_dy\n"
                                          "          >> test_case.bottom_mv_x >> test_case.bottom_mv_y;\n")
    text = change(text, "    const int mv_x = sample.mv_x, mv_y = sample.mv_y;", """    const bool bottom = sample.split_16x8 && y >= mb_size / 2;
    const int mv_x = bottom ? sample.bottom_mv_x : sample.mv_x;
    const int mv_y = bottom ? sample.bottom_mv_y : sample.mv_y;""")
    marker = "        check(dut.mvd_valid && dut.motion_inferred == (sample.direction == 4) && dut.motion_reference == handle,"
    text = change(text, marker, """        auto matches_bottom = [this, &sample]() {
            return dut.motion_split_16x8 == sample.split_16x8 && int16_t(dut.second_mvd_x) == sample.bottom_dx &&
                   int16_t(dut.second_mvd_y) == sample.bottom_dy && int16_t(dut.second_mv_x) == sample.bottom_mv_x &&
                   int16_t(dut.second_mv_y) == sample.bottom_mv_y;
        };
""" + marker)
    text = change(text, "              \"motion syntax selection or inherited L1 surface differs\");",
                  "              \"motion syntax selection or inherited L1 surface differs\");\n"
                  "        check(matches_bottom(), \"16x8 bottom motion or split flag differs\");")
    text = change(text, "                  dut.cod_range == sample.mvd_range && dut.cod_offset == sample.mvd_offset,",
                  "                  dut.cod_range == sample.mvd_range && dut.cod_offset == sample.mvd_offset && matches_bottom(),")
    path = work / f"{TOP}.cpp"
    path.write_text(text)
    return path
