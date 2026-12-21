"""Use committed raster neighbors for B coded L1 motion and spatial Direct."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / name) for name in ("b_first_row", "raster")]
from stage_b_first_row import ENTROPY as PRIOR_ENTROPY, TAIL as PRIOR_TAIL, TOP as PRIOR_TOP, change
from stage_raster import RASTER_STATE


ENTROPY = "pb_b_raster_replay_top"
MOTION = "avc_cabac_b_l1_raster_motion"
TAIL = "avc_cabac_b_raster_tail"
TOP = "sony_b_raster_tb"


def stage_motion(source, work):
    text = change(source.read_text(), "avc_cabac_p_raster_motion", MOTION)
    text = text.replace("Raster-order P motion with one L0 reference", "Raster-order B motion with one L1 reference")
    text = text.replace("skip_macroblock", "infer_direct_motion").replace("out_skipped", "out_inferred")
    text = change(text, """        if (out_inferred && (!a.available || !b.available || (a.mv_x == 0 && a.mv_y == 0) ||
                           (b.mv_x == 0 && b.mv_y == 0))) begin
            {predictor_x, predictor_y} = '0;
        end else if (prefer_a) begin""", "        if (prefer_a) begin")
    marker = "                    parts[0] <= {1'b1, 8'd0, 8'd0, predictor_x, predictor_y};"
    text = change(text, marker, marker + "\n                    out_error <= !(a.available || b.available || c_available);")
    path = work / f"{MOTION}.sv"
    path.write_text(text)
    return path


def stage_tail(source, work):
    text = change(source.read_text(), f"module {PRIOR_TAIL}", f"module {TAIL}")
    marker = "    input logic [3:0] left_chroma_ac_coded,\n"
    text = change(text, marker, marker + """    input logic top_available, top_transform_8x8,
    input logic [1:0] top_luma_bottom_edge, top_chroma_pattern, top_chroma_dc_coded,
    input logic [3:0] top_chroma_ac_coded,
""")
    for port, zero in (("top_available", "1'b0"), ("top_transform_8x8", "1'b0"), ("top_luma_bottom_edge", "'0"),
                       ("top_chroma_pattern", "'0"), ("top_chroma_dc_coded", "'0"), ("top_chroma_ac_coded", "'0")):
        text = change(text, f".{port}({zero})", f".{port}")
    path = work / f"{TAIL}.sv"
    path.write_text(text)
    return path


def stage_entropy(source, work):
    text = change(source.read_text(), f"module {PRIOR_ENTROPY}", f"module {ENTROPY}")
    marker = "    output logic [15:0] macroblock_address,\n"
    text = change(text, marker, marker + "    output logic [7:0] macroblock_x, macroblock_y,\n")
    text = change(text, "    logic left_available, left_qp_delta_nonzero, left_transform_8x8;",
                  """    logic left_available, top_available, left_skipped, top_skipped, previous_qp_delta_nonzero;
    logic left_transform_8x8, top_transform_8x8;
    logic [1:0] top_luma_bottom_edge, top_chroma_pattern, top_chroma_dc_coded;
    logic [3:0] top_chroma_ac_coded;""")
    text = change(text, """    logic [5:0] left_qp;
    logic signed [15:0] left_mv_x, left_mv_y;

    logic is_direct, direct_ready, direct_error, left_direct;
    logic skip_as_direct, current_skipped, left_skipped;
    logic coded_mvd_valid, coded_mvd_error, motion_accepted;
    logic signed [15:0] coded_mvd_x, coded_mvd_y, direct_mv_x, direct_mv_y;
    logic [15:0] direct_reference;
    logic coded_split_16x8, coded_split_8x16, retired_motion_inferred;""",
                  """    logic [5:0] previous_qp;
    logic is_direct, left_direct, top_direct, current_direct, direct_start;
    logic skip_as_direct, current_skipped, inferred_start, inferred_coded;
    logic coded_mvd_error, reference_valid;
    logic signed [15:0] coded_mvd_x, coded_mvd_y;
    logic [15:0] saved_reference;
    logic [239:0] direct_bottom_bank;
    logic [7:0] next_column;
    logic coded_split_16x8, coded_split_8x16;""")
    first = text.index("    // The syntax result can drain")
    last = text.index("    assign dispatch_enabled =", first)
    text = text[:first] + """    assign next_column = macroblock_x == 239 ? 8'd0 : macroblock_x + 1'b1;
    assign is_direct = result_mb_type == 0 && result_part_mode0 == 4 && !result_error && !result_intra;
    assign direct_start = result_valid && type_result_ready && is_direct;
    assign skip_as_direct = skip_commit && skipped && !skip_failed;
    assign inferred_start = direct_start || skip_as_direct;
    assign motion_inferred = mvd_valid && inferred_coded;
    assign mvd_error = coded_mvd_error || (mvd_valid && (!reference_valid ||
                       (motion_inferred && !(spatial_direct && direct_8x8_inference && unweighted &&
                                             single_active_l1 && colocated_intra))));
    assign mvd_x = coded_mvd_x;
    assign mvd_y = coded_mvd_y;
    assign motion_reference = saved_reference;
    assign motion_split_16x8 = coded_split_16x8;
    assign motion_split_8x16 = coded_split_8x16;
    assign {second_mvd_x, second_mvd_y, second_mv_x, second_mv_y} = (motion_split_16x8 || motion_split_8x16 || motion_split_8x8) ?
           {coded_second_mvd_x, coded_second_mvd_y, coded_second_mv_x, coded_second_mv_y} : '0;

    // A slice owns one L1 reference. Coded admission captures its handle;
    // inferred motion never samples the live per-macroblock handle.
    always_ff @(posedge clk) begin
        if (rst || (event_valid && event_ready)) begin
            {current_skipped, left_direct, top_direct, reference_valid} <= '0;
        end else begin
            if (skip_commit) current_skipped <= skip_as_direct;
            if (mvd_start) current_direct <= inferred_start;
            if (mvd_start && !inferred_start) begin
                saved_reference <= slice_l1_handle;
                reference_valid <= 1;
            end
            if (end_valid && end_ready && !end_error && !end_of_slice) begin
                left_direct <= current_direct;
                top_direct <= direct_bottom_bank[next_column];
                direct_bottom_bank[macroblock_x] <= current_direct;
            end
        end
    end

""" + text[last:]
    text = change(text, "assign mvd_start = rectangular_start || grid_start;",
                  "assign mvd_start = rectangular_start || grid_start || inferred_start;")
    text = change(text, "assign mv_x = motion_inferred ? direct_mv_x : coded_mv_x;",
                  "assign mv_x = coded_mv_x;")
    text = change(text, "assign mv_y = motion_inferred ? direct_mv_y : coded_mv_y;",
                  "assign mv_y = coded_mv_y;")
    first = text.index("    avc_uhd_toprow_inter_state left_neighbor (")
    last = text.index("    assign lookup_valid =", first)
    text = text[:first] + RASTER_STATE + text[last:]
    text = change(text, "(skipped ? direct_ready : type_mb_ready)", "(skipped ? mvd_in_ready : type_mb_ready)")
    text = change(text, "(!is_direct || direct_ready)", "(!is_direct || mvd_in_ready)")
    text = change(text, ".left_available, .left_skipped, .top_available(1'b0), .top_skipped(1'b0),",
                  ".left_available, .left_skipped, .top_available, .top_skipped,")
    text = change(text, ".left_available, .left_direct, .top_available(1'b0), .top_direct(1'b0),",
                  ".left_available, .left_direct, .top_available, .top_direct,")
    text = change(text, "avc_cabac_b_l1_grid_motion motion_difference", f"{MOTION} motion_difference")
    text = change(text, """        .commit_direct(retired_motion_inferred), .split_8x16(result_parts == 2 && result_part_width == 8),
        .split_16x8(result_parts == 2 && result_part_height == 8), .split_8x8(grid_start), .left_available,
        .left_top_mv_x(left_mv_x), .left_top_mv_y(left_mv_y),""",
                  """        .mb_x(macroblock_x), .mb_y(macroblock_y), .infer_direct_motion(inferred_start),
        .split_8x16(!inferred_start && result_parts == 2 && result_part_width == 8),
        .split_16x8(!inferred_start && result_parts == 2 && result_part_height == 8), .split_8x8(grid_start),""")
    text = change(text, """.out_valid(coded_mvd_valid), .out_ready(mvd_ready && tail_start_ready && !motion_inferred),
        .out_error(coded_mvd_error),""",
                  """.out_valid(mvd_valid), .out_ready(mvd_ready && tail_start_ready),
        .out_error(coded_mvd_error), .out_inferred(inferred_coded),""")
    text = change(text, f"{PRIOR_TAIL} tail (", f"{TAIL} tail (")
    text = change(text, ".slice_qp(left_available ? left_qp : slice_qpy[5:0]),", ".slice_qp(previous_qp),")
    text = change(text, ".left_available, .left_transform_8x8, .left_qp_delta_nonzero,",
                  """.left_available, .left_transform_8x8, .left_qp_delta_nonzero(previous_qp_delta_nonzero),
        .top_available, .top_transform_8x8, .top_luma_bottom_edge, .top_chroma_pattern,
        .top_chroma_dc_coded, .top_chroma_ac_coded,""")
    path = work / f"{ENTROPY}.sv"
    path.write_text(text)
    return path


def stage_top(source, work):
    text = change(source.read_text(), f"module {PRIOR_TOP}", f"module {TOP}")
    text = change(text, f"{PRIOR_ENTROPY} entropy", f"{ENTROPY} entropy")
    marker = "    logic predictor_ready, recon_start_ready;"
    text = change(text, marker, marker + "\n    logic [7:0] macroblock_x, macroblock_y;")
    text = change(text, ".mb_ready, .macroblock_address, .mb_slice_type,", ".mb_ready, .macroblock_address, .macroblock_x, .macroblock_y, .mb_slice_type,")
    text = change(text, ".origin_x({macroblock_address[7:0], 4'b0}), .origin_y(12'd0),",
                  ".origin_x({macroblock_x, 4'b0}), .origin_y({macroblock_y, 4'b0}),")
    path = work / f"{TOP}.sv"
    path.write_text(text)
    return path


def stage_driver(source, work, last_x):
    text = source.read_text().replace(f"V{PRIOR_TOP}", f"V{TOP}")
    text = change(text, "constexpr unsigned last_macroblock = 239;", f"constexpr unsigned last_macroblock = {last_x};")
    text = change(text, "bool split_16x8, split_8x16, split_8x8, left_transform, skipped;",
                  "bool split_16x8, split_8x16, split_8x8, skipped;\n    unsigned transform_neighbors;")
    text = change(text, "test_case.split_8x8 >> test_case.left_transform;", "test_case.split_8x8 >> test_case.transform_neighbors;")
    text = change(text, "dut.tail_update_index == 399 + sample.left_transform",
                  "dut.tail_update_index == 399 + sample.transform_neighbors")
    text = change(text, "x + mb_size * sample.x", "x + mb_size * (sample.x % 240)")
    text = change(text, "static_cast<int>(y) + dy", "static_cast<int>(y + mb_size * (sample.x / 240)) + dy")
    text = change(text, 'check(!dut.result_valid && dut.motion_inferred, "B-skip emitted a type or failed to infer Direct");',
                  'check(!dut.result_valid, "B-skip emitted a coded macroblock type");')
    path = work / f"{TOP}.cpp"
    path.write_text(text)
    return path
