"""Handle live B-skip using retained Direct motion and an empty residual."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "b_grid"))
from stage_b_grid import ENTROPY as PRIOR_ENTROPY, TOP as PRIOR_TOP, change


TOP = "sony_b_first_row_tb"
ENTROPY = "pb_b_first_row_replay_top"
TAIL = "avc_cabac_b_first_row_tail"


def stage_entropy(source, work):
    text = change(source.read_text(), f"module {PRIOR_ENTROPY} (", f"module {ENTROPY} (")
    text = change(text, "    logic is_direct, direct_ready, direct_error, left_direct;",
                  "    logic is_direct, direct_ready, direct_error, left_direct;\n"
                  "    logic skip_as_direct, current_skipped, left_skipped;")
    text = change(text, "    assign is_direct =", """    // A CABAC B-skip uses spatial Direct on this first-row L1 path.
    assign skip_as_direct = skip_commit && skipped && !skip_failed;
    always_ff @(posedge clk) begin
        if (rst || (event_valid && event_ready)) begin
            current_skipped <= 0;
            left_skipped <= 0;
        end else begin
            if (skip_commit) current_skipped <= skip_as_direct;
            if (end_valid && end_ready && !end_error && !end_of_slice) left_skipped <= current_skipped;
        end
    end

    assign is_direct =""")
    text = change(text, ".direct_valid(result_valid && type_result_ready && is_direct), .direct_ready,",
                  ".direct_valid(skip_as_direct || (result_valid && type_result_ready && is_direct)), .direct_ready,")
    text = change(text, "assign skip_ready = update_ready && (skipped || skip_failed || type_mb_ready);",
                  "assign skip_ready = update_ready && (skip_failed || (skipped ? direct_ready : type_mb_ready));")
    text = change(text, ".left_skipped(1'b0), .top_available(1'b0),", ".left_skipped, .top_available(1'b0),")
    text = change(text, "skip_error <= skipped || skip_failed;", "skip_error <= skip_failed;")
    text = change(text, "avc_cabac_toprow_inter_tail tail (", f"{TAIL} tail (")
    text = change(text, ".slice_qp(left_available ? left_qp : slice_qpy[5:0]), .transform_allowed(1'b1),",
                  ".slice_qp(left_available ? left_qp : slice_qpy[5:0]), .transform_allowed(1'b1), .skip_mb(current_skipped),")
    path = work / f"{ENTROPY}.sv"
    path.write_text(text)
    return path


def stage_tail(source, work):
    text = change(source.read_text(), "module avc_cabac_toprow_inter_tail (", f"module {TAIL} (")
    text = change(text, "    input logic transform_allowed,", "    input logic transform_allowed, skip_mb,")
    text = change(text, "    logic header_in_ready,", """    logic skipping, coded_transform_8x8;
    logic [5:0] skipped_qp, coded_qp;
    logic [3:0] coded_luma_pattern;
    logic [1:0] coded_chroma_pattern;
    logic signed [6:0] coded_qp_delta;
    logic header_in_ready,""")
    text = change(text, "    assign header_valid = phase == HEADER && header_out_valid;",
                  """    // Publish a zero-coefficient macroblock without consuming a CBP, transform or QP bin.
    assign header_valid = phase == HEADER && (skipping || header_out_valid);
    assign luma_pattern = skipping ? '0 : coded_luma_pattern;
    assign chroma_pattern = skipping ? '0 : coded_chroma_pattern;
    assign transform_8x8 = !skipping && coded_transform_8x8;
    assign qp = skipping ? skipped_qp : coded_qp;
    assign qp_delta = skipping ? '0 : coded_qp_delta;""")
    text = change(text, "!header_error && (transform_8x8 || luma_pattern == 0);",
                  "(skipping || !header_error) && (transform_8x8 || luma_pattern == 0);")
    text = change(text, "bin_req_valid = header_request;", "bin_req_valid = !skipping && header_request;")
    text = change(text, "bin_rsp_ready = header_response;", "bin_rsp_ready = !skipping && header_response;")
    text = change(text, ".in_valid(start_valid && start_ready),", ".in_valid(start_valid && start_ready && !skip_mb),")
    text = change(text, ".out_ready(phase == HEADER && header_ready),",
                  ".out_ready(phase == HEADER && header_ready && !skipping),")
    text = change(text, ".luma_pattern, .chroma_pattern, .transform_8x8, .qp, .qp_delta, .out_error(header_error)",
                  """.luma_pattern(coded_luma_pattern), .chroma_pattern(coded_chroma_pattern),
        .transform_8x8(coded_transform_8x8), .qp(coded_qp), .qp_delta(coded_qp_delta), .out_error(header_error)""")
    text = change(text, "            IDLE: if (start_valid && start_ready) begin\n                end_of_slice <= 0;",
                  """            IDLE: if (start_valid && start_ready) begin
                skipping <= skip_mb;
                skipped_qp <= slice_qp;
                end_of_slice <= 0;""")
    path = work / f"{TAIL}.sv"
    path.write_text(text)
    return path


def stage_top(source, work):
    text = change(source.read_text(), f"module {PRIOR_TOP} (", f"module {TOP} (")
    text = change(text, f"{PRIOR_ENTROPY} entropy", f"{ENTROPY} entropy")
    path = work / f"{TOP}.sv"
    path.write_text(text)
    return path


def stage_driver(source, work, last_x):
    text = source.read_text().replace(f"V{PRIOR_TOP}", f"V{TOP}")
    text = change(text, "constexpr unsigned last_macroblock = 166;", f"constexpr unsigned last_macroblock = {last_x};")
    text = change(text, "    bool split_16x8, split_8x16, split_8x8, left_transform;",
                  "    bool split_16x8, split_8x16, split_8x8, left_transform, skipped;")
    text = change(text, "    for (auto& value : test_case.skip_state) input >> value;",
                  "    for (auto& value : test_case.skip_state) input >> value;\n"
                  "    test_case.skipped = test_case.skip_state[3] != 0;")
    text = change(text, "    input >> test_case.split_8x8 >> test_case.left_transform;",
                  """    if (test_case.skipped) test_case.skip_and_type_commits = 1;
    input >> test_case.split_8x8 >> test_case.left_transform;""")
    text = change(text, "for (unsigned cycle = 0; !dut.result_valid && cycle < 400; ++cycle)",
                  "for (unsigned cycle = 0; !dut.result_valid && !(sample.skipped && skip_seen) && cycle < 400; ++cycle)")
    text = change(text, """        check(dut.result_valid && !dut.result_error && dut.result_mb_type == sample.mb_type &&
              dut.result_part_mode0 == sample.direction && dut.skip_done && !dut.skip_error && !dut.slice_error,
              "native P/B type differs");""",
                  """        check(dut.skip_done && !dut.skip_error && !dut.slice_error, "native skip state differs");
        if (sample.skipped) {
            check(!dut.result_valid && dut.motion_inferred, "B-skip emitted a type or failed to infer Direct");
        } else {
            check(dut.result_valid && !dut.result_error && dut.result_mb_type == sample.mb_type &&
                  dut.result_part_mode0 == sample.direction, "native P/B type differs");
        }""")
    text = change(text, """        dut.result_ready = 1;
        tick();
        dut.result_ready = 0;
        unsigned commit = 0, sub_commits = 0;""",
                  """        if (!sample.skipped) {
            dut.result_ready = 1;
            tick();
            dut.result_ready = 0;
        }
        unsigned commit = 0, sub_commits = 0;""")
    text = change(text, "            if (dut.tail_context_commit) {",
                  """            if (dut.tail_context_commit) {
                check(!sample.skipped, "B-skip consumed a residual header or coefficient context");""")
    text = change(text, "check(cbp_seen && transform_seen == bool(sample.cbp & 15) && !header_seen &&",
                  "check(cbp_seen == !sample.skipped && transform_seen == bool(sample.cbp & 15) && !header_seen &&")
    path = work / f"{TOP}.cpp"
    path.write_text(text)
    return path
