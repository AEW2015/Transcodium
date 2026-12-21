"""Join raster neighbors and predictor-only P_Skip to the sealed P-row path."""

from stage_mvd_replay import change


TOP = "sony_p_raster_tb"
ENTROPY = "pb_p_raster_replay_top"
TAIL = "avc_cabac_p_raster_inter_tail"

RASTER_STATE = """    avc_uhd_p_raster_syntax_state neighbors (
        .clk, .reset(rst), .new_slice(event_valid && event_ready), .begin_mb(mb_valid && mb_ready),
        .initial_qp(slice_qpy[5:0]), .skip_valid(skip_commit), .skip_bin,
        .header_valid(header_valid && header_ready), .luma_right({luma_pattern[3], luma_pattern[1]}),
        .luma_bottom(luma_pattern[3:2]), .chroma_pattern, .qp,
        .qp_delta_nonzero(qp_delta != 0), .transform_8x8,
        .coefficient_valid(block_valid && block_ready), .coefficient_index(block_index), .coefficient_coded(block_coded),
        .commit_mb(end_valid && end_ready && !end_error && !end_of_slice),
        .mb_address(macroblock_address), .mb_x(macroblock_x), .mb_y(macroblock_y),
        .left_available, .top_available, .left_skipped, .top_skipped,
        .left_luma_right_edge, .top_luma_bottom_edge, .left_chroma_pattern, .top_chroma_pattern,
        .left_chroma_dc_coded, .top_chroma_dc_coded, .left_chroma_ac_coded, .top_chroma_ac_coded,
        .left_transform_8x8, .top_transform_8x8, .previous_qp, .previous_qp_delta_nonzero
    );

"""


def stage_tail(source, work):
    text = source.read_text().replace("avc_cabac_toprow_inter_tail", TAIL, 1)
    marker = "    input logic [3:0] left_chroma_ac_coded,\n"
    text = change(text, marker, marker + """    input logic top_available, top_transform_8x8, start_skip,
    input logic [1:0] top_luma_bottom_edge, top_chroma_pattern, top_chroma_dc_coded,
    input logic [3:0] top_chroma_ac_coded,
""")
    text = change(text, "    assign header_valid = phase == HEADER && header_out_valid;", """    logic saved_skip, decoded_transform;
    logic [3:0] decoded_luma;
    logic [1:0] decoded_chroma;
    logic [5:0] decoded_qp;
    logic signed [6:0] decoded_delta;

    assign header_valid = phase == HEADER && (saved_skip || header_out_valid);
    assign luma_pattern = saved_skip ? '0 : decoded_luma;
    assign chroma_pattern = saved_skip ? '0 : decoded_chroma;
    assign transform_8x8 = !saved_skip && decoded_transform;
    assign qp = saved_skip ? slice_qp : decoded_qp;
    assign qp_delta = saved_skip ? 7'sd0 : decoded_delta;""")
    text = change(text, "header_ready && !header_error && (transform_8x8 || luma_pattern == 0)",
                  "header_ready && (saved_skip || (!header_error && (transform_8x8 || luma_pattern == 0)))")
    text = change(text, ".in_valid(start_valid && start_ready), .in_ready(header_in_ready)",
                  ".in_valid(start_valid && start_ready && !start_skip), .in_ready(header_in_ready)")
    text = change(text, ".left_available, .top_available(1'b0),", ".left_available, .top_available,")
    text = change(text, ".top_luma_bottom_edge('0)", ".top_luma_bottom_edge")
    text = change(text, ".top_chroma_pattern('0)", ".top_chroma_pattern")
    text = change(text, ".top_transform_8x8(1'b0)", ".top_transform_8x8")
    text = change(text, ".top_chroma_dc_coded('0)", ".top_chroma_dc_coded")
    text = change(text, ".top_chroma_ac_coded('0)", ".top_chroma_ac_coded")
    text = change(text, ".luma_pattern, .chroma_pattern, .transform_8x8, .qp, .qp_delta, .out_error(header_error)",
                  ".luma_pattern(decoded_luma), .chroma_pattern(decoded_chroma), .transform_8x8(decoded_transform),\n"
                  "        .qp(decoded_qp), .qp_delta(decoded_delta), .out_error(header_error)")
    text = change(text, "                bin_req_valid = header_request;", "                bin_req_valid = !saved_skip && header_request;")
    text = change(text, "                bin_rsp_ready = header_response;", "                bin_rsp_ready = !saved_skip && header_response;")
    text = change(text, "                end_of_slice <= 0;", "                saved_skip <= start_skip;\n                end_of_slice <= 0;")
    target = work / f"{TAIL}.sv"
    target.write_text(text)
    return target


def stage_entropy(source, work):
    text = source.read_text().replace("pb_p_full_row_replay_top", ENTROPY, 1)
    marker = "    output logic [15:0] macroblock_address,\n"
    text = change(text, marker, marker + "    output logic [7:0] macroblock_x, macroblock_y,\n    output logic mvd_skipped,\n")
    text = change(text, "    logic left_available, left_qp_delta_nonzero, left_transform_8x8;",
                  "    logic left_available, top_available, left_skipped, top_skipped, previous_qp_delta_nonzero;\n"
                  "    logic left_transform_8x8, top_transform_8x8, skip_motion_start;")
    text = change(text, "    logic [5:0] left_qp;",
                  "    logic [1:0] top_luma_bottom_edge, top_chroma_pattern, top_chroma_dc_coded;\n"
                  "    logic [3:0] top_chroma_ac_coded;\n    logic [5:0] previous_qp;")
    start = text.index("    avc_uhd_toprow_inter_state left_neighbor (")
    end = text.index("    assign lookup_valid =", start)
    text = text[:start] + RASTER_STATE + text[end:]
    text = change(text, "assign mvd_start = rectangular_motion_start || grid_motion_start;",
                  "assign mvd_start = rectangular_motion_start || grid_motion_start || skip_motion_start;\n"
                  "    assign skip_motion_start = skip_commit && skipped && !skip_failed;")
    text = change(text, "assign skip_ready = update_ready && (skipped || skip_failed || type_mb_ready);",
                  "assign skip_ready = update_ready && (skip_failed || (skipped ? mvd_in_ready : type_mb_ready));")
    text = change(text, ".left_available, .left_skipped(1'b0), .top_available(1'b0), .top_skipped(1'b0),",
                  ".left_available, .left_skipped, .top_available, .top_skipped,")
    text = change(text, "skip_error <= skipped || skip_failed;", "skip_error <= skip_failed;")
    text = change(text, "avc_cabac_p_row_grid_motion motion_difference", "avc_cabac_p_raster_motion motion_difference")
    marker = "        .commit_macroblock(end_valid && end_ready && !end_error && !end_of_slice),\n"
    text = change(text, marker, marker + "        .mb_x(macroblock_x), .mb_y(macroblock_y),\n")
    marker = "        .split_8x16(result_parts == 2 && result_part_width == 8),\n"
    text = change(text, marker, "        .split_8x16(!skip_motion_start && result_parts == 2 && result_part_width == 8),\n")
    text = change(text, ".split_16x8(result_parts == 2 && result_part_height == 8), .split_8x8(grid_motion_start), .left_available,",
                  ".split_16x8(!skip_motion_start && result_parts == 2 && result_part_height == 8), .split_8x8(grid_motion_start),\n"
                  "        .skip_macroblock(skip_motion_start), .out_skipped(mvd_skipped),")
    text = change(text, "avc_cabac_toprow_inter_tail tail", f"{TAIL} tail")
    text = change(text, ".slice_qp(left_available ? left_qp : slice_qpy[5:0]), .transform_allowed(1'b1),",
                  ".slice_qp(previous_qp), .transform_allowed(1'b1), .start_skip(mvd_skipped),")
    text = change(text, ".left_available, .left_transform_8x8, .left_qp_delta_nonzero,",
                  ".left_available, .left_transform_8x8, .left_qp_delta_nonzero(previous_qp_delta_nonzero),\n"
                  "        .top_available, .top_transform_8x8, .top_luma_bottom_edge, .top_chroma_pattern,\n"
                  "        .top_chroma_dc_coded, .top_chroma_ac_coded,")
    path = work / f"{ENTROPY}.sv"
    path.write_text(text)
    return path


def stage_top(source, work):
    text = source.read_text().replace("sony_p_full_row_tb", TOP, 1).replace("pb_p_full_row_replay_top", ENTROPY, 1)
    marker = "    output logic [15:0] macroblock_address,\n"
    text = change(text, marker, marker + "    output logic mvd_skipped,\n")
    text = change(text, "    logic predictor_ready, recon_start_ready;", "    logic predictor_ready, recon_start_ready;\n"
                  "    logic [7:0] macroblock_x, macroblock_y;")
    text = change(text, ".macroblock_address, .mb_slice_type,", ".macroblock_address, .macroblock_x, .macroblock_y, .mvd_skipped, .mb_slice_type,")
    text = change(text, ".origin_x({macroblock_address[7:0], 4'b0}), .origin_y(12'd0),",
                  ".origin_x({macroblock_x, 4'b0}), .origin_y({macroblock_y, 4'b0}),")
    path = work / f"{TOP}.sv"
    path.write_text(text)
    return path


def stage_driver(source, work, macroblock_limit=480):
    text = source.read_text().replace("Vsony_p_full_row_tb", f"V{TOP}")
    text = change(text, "    bool window_end;", "    bool window_end, skipped;")
    marker = "    for (auto& value : test_case.skip_state) input >> value;\n"
    text = change(text, marker, marker + "    test_case.skipped = test_case.skip_state[3] != 0;\n")
    text = change(text, "sample.x < 240 && source_data == sample.tail",
                  f"sample.x < {macroblock_limit} && source_data == sample.tail")
    text = change(text, "x + mb_size * sample.x", "x + mb_size * (sample.x % 240)")
    text = change(text, "const int anchor_y = static_cast<int>(y) + dy;", "const int anchor_y = static_cast<int>(y + mb_size * (sample.x / 240)) + dy;")
    text = change(text, "        for (unsigned cycle = 0; !dut.result_valid && cycle < 400; ++cycle) {",
                  "        for (unsigned cycle = 0; (!skip_seen || (!sample.skipped && !dut.result_valid)) && cycle < 400; ++cycle) {")
    first = text.index('        check(skip_seen, "no live skip decision retired");')
    last = text.index("        unsigned commit = 0;", first)
    text = text[:first] + """        check(skip_seen && dut.skip_done && !dut.skip_error && !dut.slice_error, "no successful live skip decision retired");
        const unsigned skip_and_type_commits = sample.skipped ? 1 : 4;
        if (sample.skipped) {
            check(!dut.result_valid, "P_Skip incorrectly emitted a coded macroblock type");
        } else {
            check(dut.result_valid && !dut.result_error && dut.result_mb_type == sample.mb_type &&
                  dut.result_part_mode0 == sample.direction, "native P type differs");
        }
        check(dut.bits_read == sample.type_bits && dut.cod_range == sample.type_range &&
              dut.cod_offset == sample.type_offset && dut.context_updates == prior_commits + skip_and_type_commits,
              "sealed post-type or skip-only state differs");
        if (!sample.skipped) {
            dut.result_ready = 1;
            tick();
            dut.result_ready = 0;
        }
""" + text[last:]
    text = text.replace("prior_commits + sample.mvd_updates.size() + 4 + (sample.mb_type == 3 ? 4 : 0)",
                        "prior_commits + sample.mvd_updates.size() + (sample.skipped ? 1 : 4) + (sample.mb_type == 3 ? 4 : 0)")
    marker = "        check(right_partition_matches(), \"right partition motion or split flag differs\");"
    text = change(text, marker, marker + "\n        check(dut.mvd_skipped == sample.skipped, \"coded and inferred motion transactions differ\");")
    text = change(text, "check(cbp_seen && transform_seen == bool(sample.cbp & 15)",
                  "check(cbp_seen == !sample.skipped && transform_seen == bool(sample.cbp & 15)")
    target = work / f"{TOP}.cpp"
    target.write_text(text)
    return target
