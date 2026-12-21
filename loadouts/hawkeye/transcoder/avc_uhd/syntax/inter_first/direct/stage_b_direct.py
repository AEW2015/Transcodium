"""Join a bounded B spatial Direct resolver to the verified top-row replay."""

from stage_mvd_replay import change


TOP = "sony_b_direct_tb"
ENTROPY = "pb_b_direct_replay_top"

PORTS = """    input  logic [15:0] slice_l1_handle,
    input  logic spatial_direct, direct_8x8_inference, unweighted, single_active_l1, colocated_intra,
    output logic motion_inferred,
    output logic [15:0] motion_reference,
"""

DIRECT = """    logic is_direct, direct_ready, direct_error, left_direct;
    logic coded_mvd_valid, coded_mvd_error, motion_accepted;
    logic signed [15:0] coded_mvd_x, coded_mvd_y, direct_mv_x, direct_mv_y;
    logic [15:0] direct_reference;

    assign is_direct = result_mb_type == 0 && result_part_mode0 == 4 && !result_error && !result_intra;
    assign motion_accepted = mvd_valid && mvd_ready && tail_start_ready && !mvd_error;
    assign mvd_valid = motion_inferred || coded_mvd_valid;
    assign mvd_error = motion_inferred ? direct_error : coded_mvd_error;
    assign mvd_x = motion_inferred ? 16'sd0 : coded_mvd_x;
    assign mvd_y = motion_inferred ? 16'sd0 : coded_mvd_y;
    assign motion_reference = motion_inferred ? direct_reference : slice_l1_handle;

    avc_uhd_b_spatial_direct_l1 spatial_l1 (
        .clk, .reset(rst), .new_slice(event_valid && event_ready), .begin_mb(mb_valid && mb_ready),
        .motion_accepted, .motion_inferred, .motion_reference,
        .retire_valid(end_valid && end_ready), .retire_keep_neighbor(!end_error && !end_of_slice), .left_direct,
        .direct_valid(result_valid && type_result_ready && is_direct), .direct_ready,
        .spatial_direct, .direct_8x8_inference, .unweighted, .single_active_l1, .colocated_intra,
        .left_available, .left_mv_x, .left_mv_y,
        .result_valid(motion_inferred), .result_ready(mvd_ready && tail_start_ready), .result_error(direct_error),
        .result_reference(direct_reference), .result_mv_x(direct_mv_x), .result_mv_y(direct_mv_y)
    );

"""


def stage_entropy(source, work):
    text = source.read_text().replace("pb_inter_toprow_replay_top", ENTROPY, 1)
    marker = "    output logic signed [15:0] mv_x, mv_y,\n"
    text = change(text, marker, marker + PORTS)
    text = change(text, "    assign dispatch_enabled =", DIRECT + "    assign dispatch_enabled =")
    text = change(text, "!type_active && !mvd_active && !tail_active && !sub_active;",
                  "!type_active && !mvd_active && !tail_active && !sub_active && !motion_inferred;")
    text = change(text, "(result_part_mode0 == 1 || result_part_mode0 == 2) && mvd_in_ready;",
                  "result_part_mode0 == 2 && single_active_l1 && unweighted && mvd_in_ready;")
    text = change(text, "    assign type_result_ready = result_ready && (!want_sub || sub_mb_ready);",
                  "    assign type_result_ready = result_ready && (!want_sub || sub_mb_ready) && (!is_direct || direct_ready);")
    for axis in ("x", "y"):
        original = f"    assign mv_{axis} = mvd_{axis} + (left_available ? left_mv_{axis} : 16'sd0);"
        text = change(text, original, f"    assign mv_{axis} = motion_inferred ? direct_mv_{axis} : "
                                       f"coded_mvd_{axis} + (left_available ? left_mv_{axis} : 16'sd0);")
    text = change(text, ".left_available, .left_direct(1'b0),", ".left_available, .left_direct,")
    text = change(text, "        .out_valid(mvd_valid), .out_ready(mvd_ready && tail_start_ready), .mvd_x, .mvd_y, .out_error(mvd_error)",
                  "        .out_valid(coded_mvd_valid), .out_ready(mvd_ready && tail_start_ready && !motion_inferred),\n"
                  "        .mvd_x(coded_mvd_x), .mvd_y(coded_mvd_y), .out_error(coded_mvd_error)")
    path = work / f"{ENTROPY}.sv"
    path.write_text(text)
    return path


def stage_top(source, work):
    text = source.read_text().replace("sony_inter_toprow_tb", TOP, 1)
    text = text.replace("pb_inter_toprow_replay_top", ENTROPY, 1)
    marker = "    output logic signed [15:0] mv_x, mv_y,\n"
    text = change(text, marker, marker + PORTS)
    marker = "        .skip_commit, .skip_bin, .skip_update_mps, .skip_update_index, .skip_update_state,"
    text = change(text, marker, "        .slice_l1_handle, .spatial_direct, .direct_8x8_inference, .unweighted,\n"
                                "        .single_active_l1, .colocated_intra, .motion_inferred, .motion_reference,\n" + marker)
    text = change(text, ".reference_handle(16'h3124)", ".reference_handle(motion_reference)")
    path = work / f"{TOP}.sv"
    path.write_text(text)
    return path
