"""Use tagged raster motion candidates for single-L0 native spatial Direct."""

from stage_au2_prefix import change


def colocated(text):
    text = change(text, "    output logic supported, result_list,\n",
                  "    output logic supported, result_list, uniform_zero, use_zero_motion,\n")
    return change(text, "    assign result_list = left_list_valid[1];",
                  "    assign uniform_zero = uniform;\n    assign use_zero_motion = zero_motion;\n"
                  "    assign result_list = left_list_valid[1];")


def entropy(text):
    text = text.replace("native_first_row_direct", "native_supported_direct")
    marker = "    logic [15:0] left_reference;\n"
    text = change(text, marker, marker + """    logic raster_admission, active_raster, colocated_uniform, colocated_zero;
    logic retained_l0_valid;
    logic [15:0] retained_l0_handle;
""")
    text = change(text, "        .supported(first_row_supported), .result_list(first_row_list),",
                  "        .supported(first_row_supported), .result_list(first_row_list),\n"
                  "        .uniform_zero(colocated_uniform), .use_zero_motion(colocated_zero),")
    text = change(text, "    assign native_supported_direct = mvd_valid && inferred_coded && active_first_row;",
                  """    assign raster_admission = inferred_start && first_row_colocated_valid && slice_top_available &&
                              spatial_direct && direct_8x8_inference && unweighted && single_active_l0 &&
                              retained_l0_valid;
    assign native_supported_direct = mvd_valid && inferred_coded && (active_first_row || active_raster);""")
    text = change(text, "(motion_inferred && !(active_first_row || (spatial_direct",
                  "(motion_inferred && !(active_first_row || active_raster || (spatial_direct")
    text = change(text, "            {current_skipped, left_direct, top_direct, reference_valid, left_ref_valid, active_first_row} <= '0;",
                  """            {current_skipped, left_direct, top_direct, reference_valid, left_ref_valid, active_first_row,
             active_raster, retained_l0_valid} <= '0;""")
    text = change(text, "                active_first_row <= first_row_admission;",
                  "                active_first_row <= first_row_admission;\n                active_raster <= raster_admission;")
    text = change(text, """                    reference_valid <= 1;
                end else if (first_row_admission) begin""",
                  """                    reference_valid <= 1;
                    if (rectangular_start && coded_uses_l0) begin
                        retained_l0_valid <= 1;
                        retained_l0_handle <= slice_l0_handle;
                    end
                end else if (raster_admission) begin
                    active_list <= 0;
                    saved_reference <= retained_l0_handle;
                    reference_valid <= 1;
                end else if (first_row_admission) begin""")
    text = change(text, "        .direct_override_valid(first_row_admission), .direct_override_x(first_row_mv_x), .direct_override_y(first_row_mv_y),",
                  """        .direct_override_valid(first_row_admission), .direct_override_x(first_row_mv_x), .direct_override_y(first_row_mv_y),
        .raster_direct_valid(raster_admission), .colocated_uniform, .colocated_zero,
        .reference_list_l1(first_row_admission ? first_row_list : !(raster_admission || (rectangular_start && coded_uses_l0))),""")
    return text


def motion(text):
    text = change(text, "// Raster-order B motion with one L1 reference. The line store holds the bottom",
                  "// Raster-order B motion for single-list partitions. The line store holds the bottom")
    text = change(text, "    input  logic direct_override_valid,\n",
                  "    input  logic direct_override_valid,\n"
                  "    input  logic raster_direct_valid, colocated_uniform, colocated_zero, reference_list_l1,\n")
    text = change(text, "        logic present, available;", "        logic present, available, list_l1;")
    text = change(text, "    logic override_saved;\n",
                  "    logic override_saved, raster_saved, uniform_saved, zero_saved, saved_list_l1;\n")
    text = change(text, "    motion_t parts[4], above_right, above_left, a, b, c_candidate;",
                  "    motion_t parts[4], above_right, above_left, a, b, c, c_candidate;")
    text = change(text, "    logic [15:0] unused_diagonal_mvd;\n",
                  "    logic [15:0] unused_diagonal_mvd;\n"
                  "    logic raster_has_l0, raster_has_l1, raster_supported;\n")
    text = change(text, """    assign {c_present, c_available, unused_diagonal_mvd, c_mv_x, c_mv_y} =
        c_candidate.present ? c_candidate : neighbor(block_x - 1, block_y - 1);""", """    assign c = c_candidate.present ? c_candidate : neighbor(block_x - 1, block_y - 1);
    assign {c_present, c_available, unused_diagonal_mvd, c_mv_x, c_mv_y} =
        {c.present, c.available, c.abs_x, c.abs_y, c.mv_x, c.mv_y};
    assign raster_has_l0 = (a.available && !a.list_l1) || (b.available && !b.list_l1) || (c.available && !c.list_l1);
    assign raster_has_l1 = (a.available && a.list_l1) || (b.available && b.list_l1) || (c.available && c.list_l1);
    assign raster_supported = raster_has_l0 && !raster_has_l1 &&
                              (uniform_saved || {predictor_x, predictor_y} == 0);""")
    text = change(text, """                    bottom_bank[mb_x][cell_id] <= commit_intra_macroblock ? {2'b10, 48'd0} :
                        parts[part_at(cell_id >= 2, 1'b1)];
                    left_edge[cell_id] <= commit_intra_macroblock ? {2'b10, 48'd0} :""",
                  """                    bottom_bank[mb_x][cell_id] <= commit_intra_macroblock ? {2'b10, 49'd0} :
                        parts[part_at(cell_id >= 2, 1'b1)];
                    left_edge[cell_id] <= commit_intra_macroblock ? {2'b10, 49'd0} :""")
    text = change(text, "                    override_saved <= direct_override_valid;\n",
                  """                    override_saved <= direct_override_valid;
                    raster_saved <= raster_direct_valid;
                    uniform_saved <= colocated_uniform;
                    zero_saved <= colocated_zero;
                    saved_list_l1 <= reference_list_l1;
""")
    text = change(text, """                    parts[0] <= {2'b11, 8'd0, 8'd0, override_saved ? override_mv_x : predictor_x,
                                                       override_saved ? override_mv_y : predictor_y};
                    out_error <= !(override_saved || a_matches || b_matches || c_available);""",
                  """                    if (raster_saved) begin
                        parts[0] <= {2'b11, saved_list_l1, 16'd0, zero_saved ? 16'sd0 : predictor_x,
                                                                 zero_saved ? 16'sd0 : predictor_y};
                        out_error <= !raster_supported;
                    end else begin
                        parts[0] <= {2'b11, saved_list_l1, 16'd0, override_saved ? override_mv_x : predictor_x,
                                                                 override_saved ? override_mv_y : predictor_y};
                        out_error <= !(override_saved || a_matches || b_matches || c_available);
                    end""")
    return change(text, "parts[partition] <= {2'b11, magnitude(mvd_x), magnitude(mvd_y),",
                  "parts[partition] <= {2'b11, saved_list_l1, magnitude(mvd_x), magnitude(mvd_y),")


def top(text):
    return text.replace("native_first_row_direct", "native_supported_direct")


def driver(text):
    text = text.replace("native_first_row_direct", "native_supported_direct")
    text = change(text, "check(sample.x < 240 && (sample.direction == 1 || sample.direction == 4),",
                  "check(sample.x < 480 && (sample.direction == 1 || sample.direction == 4),")
    text = change(text, "check(count > 2 && count <= 240, \"expected a bounded prefix of the original first row\");",
                  "check(count > 240 && count <= 480, \"expected a bounded second-row continuation\");")
    return change(text, '    std::cout << "FIRST_ROW_TOTAL " << count',
                  '    std::cout << "TWO_ROW_TOTAL " << count')
