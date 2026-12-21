"""Enable both rectangular orientations on the checked B split datapath."""

from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "b_split"))
from stage_b_split import change


TOP = "sony_b_rect_tb"
ENTROPY = "pb_b_rect_replay_top"


def stage_entropy(source, work):
    text = change(source.read_text(), "module pb_b_split_replay_top (", f"module {ENTROPY} (")
    text = change(text, "output logic motion_split_16x8,", "output logic motion_split_16x8, motion_split_8x16,")
    text = change(text, """                       result_part_width == 16 && result_part_mode0 == 2 && single_active_l1 && unweighted &&
                       ((result_parts == 1 && result_part_height == 16) ||
                        (result_parts == 2 && result_part_height == 8 && result_part_mode1 == 2)) && mvd_in_ready;""",
                  """                       result_part_mode0 == 2 && single_active_l1 && unweighted && mvd_in_ready &&
                       ((result_parts == 1 && result_part_width == 16 && result_part_height == 16) ||
                        (result_parts == 2 && result_part_mode1 == 2 &&
                         ((result_part_width == 16 && result_part_height == 8) ||
                          (result_part_width == 8 && result_part_height == 16))));""")
    text = change(text, "logic coded_split_16x8, retired_motion_inferred;",
                  "logic coded_split_16x8, coded_split_8x16, retired_motion_inferred;")
    text = change(text, "    assign motion_split_16x8 = !motion_inferred && coded_split_16x8;",
                  "    assign motion_split_16x8 = !motion_inferred && coded_split_16x8;\n"
                  "    assign motion_split_8x16 = !motion_inferred && coded_split_8x16;")
    text = change(text, "{second_mvd_x, second_mvd_y, second_mv_x, second_mv_y} = motion_split_16x8 ?",
                  "{second_mvd_x, second_mvd_y, second_mv_x, second_mv_y} = (motion_split_16x8 || motion_split_8x16) ?")
    text = change(text, ".split_8x16(1'b0), .split_16x8(result_parts == 2),",
                  ".split_8x16(result_parts == 2 && result_part_width == 8),\n"
                  "        .split_16x8(result_parts == 2 && result_part_height == 8),")
    text = change(text, ".out_split_8x16(), .out_split_16x8(coded_split_16x8)",
                  ".out_split_8x16(coded_split_8x16), .out_split_16x8(coded_split_16x8)")
    path = work / f"{ENTROPY}.sv"
    path.write_text(text)
    return path


def stage_top(source, work):
    text = change(source.read_text(), "module sony_b_split_tb (", f"module {TOP} (")
    text = change(text, "output logic motion_split_16x8,", "output logic motion_split_16x8, motion_split_8x16,")
    text = change(text, "pb_b_split_replay_top entropy", f"{ENTROPY} entropy")
    text = change(text, ".motion_split_16x8, .second_mvd_x,", ".motion_split_16x8, .motion_split_8x16, .second_mvd_x,")
    text = change(text, ".split_8x16(1'b0), .split_16x8(motion_split_16x8),",
                  ".split_8x16(motion_split_8x16), .split_16x8(motion_split_16x8),")
    path = work / f"{TOP}.sv"
    path.write_text(text)
    return path


def stage_driver(source, work, last_x):
    text = source.read_text().replace("Vsony_b_split_tb", f"V{TOP}")
    text = change(text, "constexpr unsigned last_macroblock = 10;", f"constexpr unsigned last_macroblock = {last_x};")
    text = change(text, "bool split_16x8;", "bool split_16x8, split_8x16;")
    text = change(text, ">> test_case.bottom_mv_x >> test_case.bottom_mv_y;",
                  ">> test_case.bottom_mv_x >> test_case.bottom_mv_y >> test_case.split_8x16;")
    text = change(text, "const bool bottom = sample.split_16x8 && y >= mb_size / 2;", """const bool second = (sample.split_16x8 && y >= mb_size / 2) ||
                        (sample.split_8x16 && x >= mb_size / 2);""")
    text = text.replace("bottom ? sample.bottom_", "second ? sample.second_")
    text = text.replace("bottom_", "second_").replace("matches_bottom", "matches_second")
    text = change(text, "return dut.motion_split_16x8 == sample.split_16x8 && int16_t(dut.second_mvd_x) == sample.second_dx &&",
                  "return dut.motion_split_16x8 == sample.split_16x8 && dut.motion_split_8x16 == sample.split_8x16 &&\n"
                  "                   int16_t(dut.second_mvd_x) == sample.second_dx &&")
    text = change(text, '"16x8 bottom motion or split flag differs"', '"second partition motion or split direction differs"')
    text = change(text, """                check(dut.mvd_update_index == state[0] && dut.mvd_update_state == state[1] &&
                      dut.mvd_update_mps == state[2], "MVD context bank or update order differs");""",
                  """                if (dut.mvd_update_index != state[0] || dut.mvd_update_state != state[1] || dut.mvd_update_mps != state[2]) {
                    throw std::runtime_error("MVD context update " + std::to_string(commit - 1) + " at bit " +
                        std::to_string(dut.bits_read) + ": expected " + std::to_string(state[0]) + "/" +
                        std::to_string(state[1]) + "/" + std::to_string(state[2]) + ", got " +
                        std::to_string(dut.mvd_update_index) + "/" + std::to_string(dut.mvd_update_state) + "/" +
                        std::to_string(dut.mvd_update_mps));
                }""")
    path = work / f"{TOP}.cpp"
    path.write_text(text)
    return path
