"""Join the sealed P/B type test path to the shared-bank MVD worker in scratch."""

def change(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"sealed replay source differs at {old}")
    return source.replace(old, new)


def stage(source_path, work):
    source = source_path.read_text().replace("pb_mb_type_replay_top", "pb_first_mvd_replay_top", 1)
    source = change(source, "    output logic [11:0]  sub_counts, sub_modes", """    output logic [11:0]  sub_counts, sub_modes,
    output logic         mvd_valid, mvd_error,
    input  logic         mvd_ready,
    output logic signed [15:0] mvd_x, mvd_y,
    output logic         mvd_context_commit, mvd_update_mps,
    output logic [8:0]   mvd_update_index,
    output logic [5:0]   mvd_update_state""")
    source = change(source, "    logic [6:0] cached_context;", """    logic [6:0] cached_context;
    logic mvd_active, mvd_start, mvd_in_ready;
    logic mv_req, mv_req_ready, mv_rsp, mv_rsp_ready, mv_rsp_value, mv_rsp_error;
    logic [1:0] mv_mode, mv_cmd_mode;
    logic [8:0] mv_context, mv_lookup_index;
    logic mv_lookup_valid, mv_cmd_valid, mv_cmd_mps, mv_cabac_rsp_ready;
    logic [5:0] mv_cmd_state;

    assign mvd_start = result_valid && type_result_ready && !want_sub && !result_error && !result_intra &&
                       result_parts == 1 && result_part_width == 16 && result_part_height == 16 &&
                       (result_part_mode0 == 1 || result_part_mode0 == 2) && mvd_in_ready;""")
    for lhs, rhs in (("lookup_valid", "mv_lookup_valid"), ("lookup_index", "mv_lookup_index"),
                     ("cmd_valid", "mv_cmd_valid"), ("cmd_mode", "mv_cmd_mode"), ("cmd_state", "mv_cmd_state"),
                     ("cmd_mps", "mv_cmd_mps"), ("rsp_ready", "mv_cabac_rsp_ready && update_ready"),
                     ("update_valid", "mvd_context_commit"), ("update_index", "mvd_update_index"),
                     ("update_state", "mvd_update_state"), ("update_mps", "mvd_update_mps")):
        source = change(source, f"assign {lhs} = sub_active ?", f"assign {lhs} = mvd_active ? {rhs} : sub_active ?")
    marker = "    always_ff @(posedge clk) begin"
    source = change(source, marker, """    avc_cabac_mvd motion_difference (
        .clk, .rst, .in_valid(mvd_start), .in_ready(mvd_in_ready), .neighbor_x_sum('0), .neighbor_y_sum('0),
        .bin_req_valid(mv_req), .bin_req_ready(mv_req_ready), .bin_req_mode(mv_mode), .bin_req_context(mv_context),
        .bin_rsp_valid(mv_rsp), .bin_rsp_ready(mv_rsp_ready), .bin_rsp_value(mv_rsp_value), .bin_rsp_error(mv_rsp_error),
        .out_valid(mvd_valid), .out_ready(mvd_ready), .mvd_x, .mvd_y, .out_error(mvd_error)
    );
    avc_cabac_residual_context mvd_context (
        .clk, .rst, .request_valid(mv_req), .request_ready(mv_req_ready), .request_mode(mv_mode),
        .request_context(mv_context), .response_valid(mv_rsp), .response_ready(mv_rsp_ready),
        .response_bin(mv_rsp_value), .response_error(mv_rsp_error),
        .lookup_valid(mv_lookup_valid), .lookup_index(mv_lookup_index), .context_valid, .context_state, .context_mps,
        .update_valid(mvd_context_commit), .update_index(mvd_update_index), .update_state(mvd_update_state),
        .update_mps(mvd_update_mps), .cmd_valid(mv_cmd_valid), .cmd_ready(mvd_active && cmd_ready),
        .cmd_mode(mv_cmd_mode), .cmd_state(mv_cmd_state), .cmd_mps(mv_cmd_mps),
        .rsp_valid(mvd_active && update_ready && rsp_valid), .rsp_ready(mv_cabac_rsp_ready),
        .rsp_bin, .rsp_context_valid, .rsp_state, .rsp_mps, .rsp_error
    );

""" + marker)
    source = change(source, "            type_active <= 0;", "            type_active <= 0;\n            mvd_active <= 0;")
    source = change(source, "            if (type_mb_valid && type_mb_ready) type_active <= 1;",
                    "            if (mvd_start) mvd_active <= 1;\n"
                    "            if (mvd_valid && mvd_ready) mvd_active <= 0;\n"
                    "            if (type_mb_valid && type_mb_ready) type_active <= 1;")
    path = work / "pb_first_mvd_replay_top.sv"
    path.write_text(source)
    return path
