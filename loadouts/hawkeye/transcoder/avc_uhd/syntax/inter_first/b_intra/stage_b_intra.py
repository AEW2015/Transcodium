"""Attach the shared intra workers and publish their edges on the B raster path."""

from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
INTER = HERE.parent
sys.path[:0] = [str(INTER / name) for name in ("b_dispatch", "intra_handoff", "intra_resume", "intra_chroma",
                                               "intra_adjacent", "p_slice_restart", "mvd")]
from stage_b_dispatch import ENTROPY as PRIOR_ENTROPY, MOTION as PRIOR_MOTION, TOP as PRIOR_TOP, change
import stage_handoff as handoff
import stage_resume as resume
import stage_chroma as chroma
import stage_adjacent as adjacent
from stage_slice_restart import stage_local_modes, stage_pixels


ENTROPY = "pb_b_intra_replay_top"
MOTION = "avc_cabac_b_l1_intra_motion"
TOP = "sony_b_intra_tb"


def stage_entropy(source, work):
    path = work / f"{ENTROPY}.sv"
    path.write_text(change(source.read_text(), PRIOR_ENTROPY, ENTROPY))
    handoff.stage_entropy(path)
    resume.stage_entropy(path)
    adjacent.stage_entropy(path)
    text = path.read_text()
    text = change(text, ".mb_x(macroblock_x), .mb_y(macroblock_y),\n        .inter_commit",
                  ".mb_x(macroblock_x), .slice_top_available,\n        .inter_commit")
    text = change(text, "(!is_direct || mvd_in_ready);", "(!is_direct || mvd_in_ready) && (!result_intra || intra_ready);")
    text = change(text, """            if (end_valid && end_ready && !end_error && !end_of_slice) begin
                left_direct <= current_direct;
                top_direct <= direct_bottom_bank[next_column];
                direct_bottom_bank[macroblock_x] <= current_direct;""",
                  """            if (commit_intra || (end_valid && end_ready && !end_error && !end_of_slice)) begin
                left_direct <= !commit_intra && current_direct;
                top_direct <= direct_bottom_bank[next_column];
                direct_bottom_bank[macroblock_x] <= !commit_intra && current_direct;""")
    text = change(text, f"{PRIOR_MOTION} motion_difference", f"{MOTION} motion_difference")
    path.write_text(text)
    return path


def stage_motion(source, work):
    text = change(source.read_text(), PRIOR_MOTION, MOTION)
    text = change(text, "new_slice, commit_macroblock,", "new_slice, commit_macroblock, commit_intra_macroblock,")
    text = change(text, "        logic available;", "        logic present, available;")
    text = change(text, "    logic c_available;", "    logic c_present, c_available;")
    text = change(text, "assign {c_available, unused_diagonal_mvd, c_mv_x, c_mv_y}",
                  "assign {c_present, c_available, unused_diagonal_mvd, c_mv_x, c_mv_y}")
    text = change(text, "c_candidate.available ? c_candidate", "c_candidate.present ? c_candidate")
    text = change(text, "    logic prefer_a, prefer_b, prefer_c;", "    logic prefer_a, prefer_b, prefer_c, a_matches, b_matches;")
    text = text.replace("a.available", "a_matches").replace("b.available", "b_matches")
    text = change(text, "    assign prefer_a =", """    assign a_matches = a.present && a.available;
    assign b_matches = b.present && b.available;
    assign prefer_a =""")
    text = change(text, "if (commit_macroblock) begin", "if (commit_macroblock || commit_intra_macroblock) begin")
    text = change(text, """                    bottom_bank[mb_x][cell_id] <= parts[part_at(cell_id >= 2, 1'b1)];
                    left_edge[cell_id] <= parts[part_at(1'b1, cell_id >= 2)];""",
                  """                    // An intra neighbor is present in this slice and does not use L1.
                    bottom_bank[mb_x][cell_id] <= commit_intra_macroblock ? {2'b10, 48'd0} :
                        parts[part_at(cell_id >= 2, 1'b1)];
                    left_edge[cell_id] <= commit_intra_macroblock ? {2'b10, 48'd0} :
                        parts[part_at(1'b1, cell_id >= 2)];""")
    text = change(text, "parts[0] <= {1'b1, 8'd0", "parts[0] <= {2'b11, 8'd0")
    text = change(text, "parts[partition] <= {1'b1, magnitude", "parts[partition] <= {2'b11, magnitude")
    text = change(text, """        end else begin
            {predictor_x, predictor_y} = {c_mv_x, c_mv_y};
        end""", """        end else if (c_present) begin
            {predictor_x, predictor_y} = {c_mv_x, c_mv_y};
        end else begin
            {predictor_x, predictor_y} = '0;
        end""")
    path = work / f"{MOTION}.sv"
    path.write_text(text)
    return path


def stage_edges(source, work):
    path = resume.stage_edges(source, work)
    stage_pixels(path)
    chroma.stage_edge_readback(path)
    return path


def stage_top(source, work):
    path = work / f"{TOP}.sv"
    text = change(source.read_text(), PRIOR_TOP, TOP)
    path.write_text(change(text, PRIOR_ENTROPY, "pb_p_raster_replay_top"))
    handoff.stage_top(path)
    resume.stage_top(path)
    chroma.stage_top(path)
    adjacent.stage_top(path)
    text = change(path.read_text(), "pb_p_raster_replay_top", ENTROPY)
    text = change(text, ".begin_mb(mb_valid && mb_ready), .mb_x(macroblock_x), .mb_y(macroblock_y),",
                  ".begin_mb(mb_valid && mb_ready), .mb_x(macroblock_x), .slice_top_available,")
    path.write_text(text)
    return path


def stage_case_header(work):
    text = (INTER / "intra_handoff/p_intra_case.inc").read_text()
    marker = "    std::array<uint8_t, 64> weights{};"
    text = change(text, marker, marker + "\n    std::array<uint8_t, 16> cb_weights{}, cr_weights{};")
    text = change(text, "    bytes(test.pixels);", "    bytes(test.pixels);\n    bytes(test.cb_weights);\n    bytes(test.cr_weights);")
    path = work / "b_intra_case.inc"
    path.write_text(text)
    return path


def stage_predict_header(work):
    text = (INTER / "intra_handoff/p_intra_predict.inc").read_text()
    marker = "    void load_intra_weights(const IntraCase& test) {"
    text = change(text, marker, marker + """
        intra_replay = &test;
        for (unsigned i = 0; i < test.cb_weights.size(); i += 4) {
            dut.intra_cb_weights[i/4] = 0;
            dut.intra_cr_weights[i/4] = 0;
            for (unsigned b = 0; b < 4; ++b) {
                dut.intra_cb_weights[i/4] |= uint32_t(test.cb_weights[i+b]) << (8*b);
                dut.intra_cr_weights[i/4] |= uint32_t(test.cr_weights[i+b]) << (8*b);
            }
        }
""")
    text = change(text, "        const auto started_at = cycles();\n", "")
    text = change(text, "bool saw_end = false, drained = false;", "bool saw_end = false, saw_chroma_context = false;")
    text = change(text, "outputs != 6 || !drained", "outputs != 6")
    text = change(text, "            dut.slice_finish = saw_end && !drained;", "            dut.slice_finish = 0;")
    text = change(text, """        check(state() == test.previous, "entry state differs from previous MB's terminating bin");""",
                  """        check(state() == test.previous, "entry state differs from previous MB's terminating bin");
        dut.result_ready = 0;""")
    text = change(text, "dut.result_intra && !dut.result_error && state() == test.type",
                  "dut.result_intra && dut.result_mb_type == 23 && !dut.result_error && state() == test.type")
    marker = "            if (dut.intra_modes_valid) {"
    text = change(text, marker, """            if (dut.intra_chroma_context_valid) {
                check(!saw_chroma_context && dut.intra_chroma_context == 64 &&
                      dut.intra_left_modes == 0x2222 && dut.intra_top_modes == 0x2222 &&
                      !dut.intra_left_chroma_nonzero && !dut.intra_top_chroma_nonzero,
                      "B intra mode history or chroma CABAC context differs");
                saw_chroma_context = true;
            }
""" + marker)
    text = change(text, """                check(dut.above_available && dut.west_available && dut.above_right_available,
                      "expected three available edges in current picture");""",
                  """                check(!dut.slice_top_available && !dut.above_available && dut.west_available && !dut.above_right_available,
                      "B intra on the first slice row needs only the west edge");""")
    text = change(text, "            if (dut.slice_complete) drained = true;",
                  "            check(!dut.event_ready && !dut.slice_complete, \"B intra reset or drained the active slice\");")
    text = change(text, "saw_end && blocks == 14 &&", "saw_end && saw_chroma_context && blocks == 14 &&")
    text = change(text, "!dut.slice_error && bytes_accepted == source_data.size()", "!dut.slice_error && dut.macroblock_address == test.address + 1")
    text = change(text, "test.edges.size() << ' ' << backpressure << ' ' << cycles() - started_at << '\\n';",
                  "32 << ' ' << backpressure << '\\n';")
    text += "\n" + (INTER / "intra_resume/verify_intra_publication.inc").read_text()
    edge_check = (INTER / "intra_chroma/check_coded_intra_edges.inc").read_text()
    edge_check = change(edge_check, "void check_coded_intra_edges(const IntraCase& test, unsigned gap)",
                        "void verify_committed_edges(const IntraCase& test)")
    first = edge_check.index("        dut.slice_finish = 1;")
    last = edge_check.index('        std::cout << "INTRA_EDGES "', first)
    text += "\n" + edge_check[:first] + edge_check[last:]
    path = work / "b_intra_predict.inc"
    path.write_text(text)
    return path


def stage_driver(source, work, last):
    text = source.read_text().replace(f"V{PRIOR_TOP}", f"V{TOP}")
    text = change(text, """constexpr unsigned last_macroblock = 7919;
constexpr bool second_slice_terminates = true;""",
                  f"""constexpr unsigned third_slice_start = 7920;
constexpr unsigned last_macroblock = {last};""")
    text = change(text, "sample.x == 0 || sample.x == second_slice_start;", "sample.x == 0 || sample.x == second_slice_start || sample.x == third_slice_start;")
    text = change(text, "const unsigned origin = sample.x >= second_slice_start ? second_slice_start : 0;",
                  "const unsigned origin = sample.x >= third_slice_start ? third_slice_start : sample.x >= second_slice_start ? second_slice_start : 0;")
    text = change(text, "sample.x + 1 == second_slice_start || sample.x == last_macroblock;",
                  "sample.x + 1 == second_slice_start || sample.x + 1 == third_slice_start || sample.x == last_macroblock;")
    text = change(text, """const bool original_terminates = sample.x + 1 == second_slice_start ||
                    (sample.x == last_macroblock && second_slice_terminates);""",
                  "const bool original_terminates = sample.x + 1 == second_slice_start || sample.x + 1 == third_slice_start;")
    text = change(text, "class Predictor {", '#include "b_intra_case.inc"\n\nclass Predictor {')
    marker = "    std::vector<uint8_t> source_data;"
    text = change(text, marker, marker + "\n    const IntraCase* intra_replay = nullptr;\n    unsigned publication_matches = 0;")
    text = change(text, "        start(sample, gap);", "        start(sample, gap);\n        verify_intra_publication(sample.x);")
    marker = "        return {fetches, clamps, tail_commits, header_stalls, block_stalls, end_stalls, pixel_stalls};\n    }"
    text = change(text, marker, marker + '\n\n#include "b_intra_predict.inc"\n')
    text = change(text, """    check(argc == 5, "expected native I420 reference, two original CABAC vectors, and stall count");
    const auto reference = frames(argv[1]);
    const unsigned gap = std::stoul(argv[4]);
    Predictor dut;
    NativeCase sample;
    for (const auto path : {argv[2], argv[3]}) {
        std::ifstream input(path);""",
                  """    check(argc == 5 || argc == 7, "expected L1 picture, stall count, intra vector and one or three original VCL vectors");
    const auto reference = frames(argv[1]);
    const unsigned gap = std::stoul(argv[2]);
    const IntraCase intra = read_intra(argv[3]);
    Predictor dut;
    dut.load_intra_weights(intra);
    NativeCase sample;
    for (int arg = 4; arg < argc; ++arg) {
        std::ifstream input(argv[arg]);""")
    text = change(text, "            try {\n                const auto result = dut.predict(reference, sample, gap);",
                  """            try {
                if (sample.x == intra.address + 1) {
                    dut.finish_intra(intra, gap);
                    dut.verify_committed_edges(intra);
                }
                const auto result = dut.predict(reference, sample, gap);""")
    text = change(text, """        check(input.eof(), "unexpected trailing native CABAC data");
    }
    return 0;""",
                  """        check(input.eof(), "unexpected trailing native CABAC data");
    }
    check(dut.intra_publication_matches() == 32, "next B macroblock did not read the published west edge");
    return 0;""")
    path = work / f"{TOP}.cpp"
    path.write_text(text)
    return path
