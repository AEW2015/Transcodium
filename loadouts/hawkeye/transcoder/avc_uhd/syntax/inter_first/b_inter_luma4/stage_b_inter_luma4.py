"""Adapt the sealed inter 4x4 workers to the B Direct raster path."""

from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
P_STAGE = HERE.parent / "p_inter_luma4"
sys.path[:0] = [str(P_STAGE), str(HERE.parent / "mvd")]
import stage_inter_luma4 as shared
from stage_mvd_replay import change


def stage_tail(source, work):
    path = work / source.name
    text = change(source.read_text(), "(skipping || !header_error) && (transform_8x8 || luma_pattern == 0)",
                  "(saved_skip || (!header_error && (transform_8x8 || luma_pattern == 0)))")
    path.write_text(text)
    shared.stage_tail(path)
    path.write_text(change(path.read_text(), "(saved_skip || !header_error)", "(skipping || !header_error)"))
    return path


def stage_entropy(source, work):
    path = work / source.name
    text = change(source.read_text(), "avc_uhd_b_dispatch_syntax_state neighbors", "avc_uhd_p_raster_syntax_state neighbors")
    path.write_text(text)
    shared.stage_entropy(path)
    path.write_text(change(path.read_text(), "avc_uhd_p_raster_syntax_state neighbors", "avc_uhd_b_dispatch_syntax_state neighbors"))
    return path


def stage_top(source, work):
    path = work / source.name
    text = change(source.read_text(), "pb_b_intra_replay_top entropy", "pb_p_raster_replay_top entropy")
    path.write_text(text)
    shared.stage_top(path)
    path.write_text(change(path.read_text(), "pb_p_raster_replay_top entropy", "pb_b_intra_replay_top entropy"))
    return path


def stage_driver(source, work):
    text = change(source.read_text(), "constexpr unsigned last_macroblock = 8913;", "constexpr unsigned last_macroblock = 8915;")
    text = change(text, "    std::array<Block, 14> blocks{};", "    std::vector<Block> blocks;")
    text = change(text, "    std::array<uint8_t, 16> cb_weights{}, cr_weights{};",
                  "    std::array<uint8_t, 16> luma4_weights{}, cb_weights{}, cr_weights{};")
    text = change(text, "    read_bytes(test_case.luma_weights);", "    read_bytes(test_case.luma_weights);\n    read_bytes(test_case.luma4_weights);")
    text = change(text, "    for (auto& block : test_case.blocks) {",
                  """    test_case.blocks.resize(!test_case.transform && (test_case.cbp & 15) ? 26 : 14);
    for (auto& block : test_case.blocks) {""")
    text = change(text, "            drive_weights(dut.luma_weights, sample.luma_weights);",
                  "            drive_weights(dut.luma_weights, sample.luma_weights);\n            drive_weights(dut.luma4_weights, sample.luma4_weights);")
    marker = "                if (dut.header_ready) header_seen = true;\n"
    text = change(text, marker, """                check(dut.luma_transform4 == (!sample.transform && (sample.cbp & 15)),
                      "B inter luma transform worker selection differs");
                if (sample.x == 8914) {
                    check(dut.left_luma4_coded == 15 && dut.top_luma4_coded == 15,
                          "B inter4 effective left or top coded-block flags differ");
                }
""" + marker)
    text = change(text, "        check(blocks == 14 && header_seen && end_seen",
                  "        check(blocks == sample.blocks.size() && header_seen && end_seen")
    marker = "        return {fetches, clamps, tail_commits, header_stalls, block_stalls, end_stalls, pixel_stalls};"
    text = change(text, marker, """        if (sample.x == 8914) {
            check(blocks == 26 && sample.direction == 4, "first native B inter4 did not retire 26 Direct residual slots");
            std::cout << "INTER4 " << sample.x << ' ' << blocks << " 15 15\\n";
        }
""" + marker)
    path = work / source.name
    path.write_text(text)
    return path
