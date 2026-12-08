"""Reuse the rectangular row pipeline with the four-block P_8x8 motion grid."""

from stage_mvd_replay import change


TOP = "sony_p_full_row_tb"
ENTROPY = "pb_p_full_row_replay_top"
PREDICTOR = "avc_uhd_inter_p_grid_predict"
MOTION = "avc_cabac_p_row_grid_motion"

MVD_PORTS = """    output logic signed [15:0] third_mvd_x, third_mvd_y, third_mv_x, third_mv_y,
    output logic signed [15:0] fourth_mvd_x, fourth_mvd_y, fourth_mv_x, fourth_mv_y,
"""

MEDIAN = """    function automatic logic signed [15:0] median(input logic signed [15:0] a, b, c);
        if ((a <= b && b <= c) || (c <= b && b <= a)) return b;
        if ((b <= a && a <= c) || (c <= a && a <= b)) return a;
        return c;
    endfunction

"""


def stage_motion(source, work):
    text = source.read_text().replace("avc_cabac_p_row_motion", MOTION, 1)
    text = change(text, "input  logic split_8x16, split_16x8, left_available,", "input  logic split_8x16, split_16x8, split_8x8, left_available,")
    text = change(text, "out_error, out_split_8x16, out_split_16x8,", "out_error, out_split_8x16, out_split_16x8, out_split_8x8,")
    text = change(text, "    output logic signed [15:0] second_mvd_x, second_mvd_y, second_mv_x, second_mv_y\n",
                  MVD_PORTS + "    output logic signed [15:0] second_mvd_x, second_mvd_y, second_mv_x, second_mv_y\n")
    text = change(text, "    logic second_partition, worker_ready, worker_valid, worker_error, have_left;",
                  "    logic worker_ready, worker_valid, worker_error, have_left;\n    logic [1:0] active_partition;")
    text = change(text, "    assign in_ready =", MEDIAN + "    assign in_ready =")
    text = change(text, "if (out_split_8x16 || (out_split_16x8 && row == 1)) begin", """if (out_split_8x8 && row == 1) begin
                        {edge_abs_x[row], edge_abs_y[row]} <= {magnitude(fourth_mvd_x), magnitude(fourth_mvd_y)};
                        {edge_mv_x[row], edge_mv_y[row]} <= {fourth_mv_x, fourth_mv_y};
                    end else if (out_split_8x8 || out_split_8x16 || (out_split_16x8 && row == 1)) begin""")
    text = change(text, "second_partition <= 0;", "active_partition <= 0;")
    text = change(text, "{out_split_8x16, out_split_16x8} <= {split_8x16, split_16x8};",
                  "{out_split_8x16, out_split_16x8, out_split_8x8} <= {split_8x16, split_16x8, split_8x8};")
    marker = "                    {second_mvd_x, second_mvd_y, second_mv_x, second_mv_y} <= '0;\n"
    text = change(text, marker, marker + "                    {third_mvd_x, third_mvd_y, third_mv_x, third_mv_y} <= '0;\n"
                                        "                    {fourth_mvd_x, fourth_mvd_y, fourth_mv_x, fourth_mv_y} <= '0;\n")
    text = change(text, """                    if (second_partition) begin
                        {second_mvd_x, second_mvd_y, second_mv_x, second_mv_y} <=
                            {decoded_mvd_x, decoded_mvd_y, decoded_mv_x, decoded_mv_y};
                        out_error <= worker_error;
                        phase <= OUTPUT;
                    end else begin""", """                    if (active_partition == 3) begin
                        {fourth_mvd_x, fourth_mvd_y, fourth_mv_x, fourth_mv_y} <=
                            {decoded_mvd_x, decoded_mvd_y, decoded_mv_x, decoded_mv_y};
                        out_error <= worker_error;
                        phase <= OUTPUT;
                    end else if (active_partition == 2) begin
                        {third_mvd_x, third_mvd_y, third_mv_x, third_mv_y} <=
                            {decoded_mvd_x, decoded_mvd_y, decoded_mv_x, decoded_mv_y};
                        if (worker_error) begin
                            out_error <= 1;
                            phase <= OUTPUT;
                        end else begin
                            // A=third, B=second, and D=first replace unavailable C.
                            predictor_x <= median(decoded_mv_x, second_mv_x, first_mv_x);
                            predictor_y <= median(decoded_mv_y, second_mv_y, first_mv_y);
                            neighbor_abs_x <= magnitude(decoded_mvd_x) + magnitude(second_mvd_x);
                            neighbor_abs_y <= magnitude(decoded_mvd_y) + magnitude(second_mvd_y);
                            active_partition <= 3;
                            phase <= WORKER_START;
                        end
                    end else if (active_partition == 1) begin
                        {second_mvd_x, second_mvd_y, second_mv_x, second_mv_y} <=
                            {decoded_mvd_x, decoded_mvd_y, decoded_mv_x, decoded_mv_y};
                        if (out_split_8x8 && !worker_error) begin
                            // A=lower left edge, B=first, C=second.
                            predictor_x <= median(have_left ? edge_mv_x[1] : 16'sd0, first_mv_x, decoded_mv_x);
                            predictor_y <= median(have_left ? edge_mv_y[1] : 16'sd0, first_mv_y, decoded_mv_y);
                            neighbor_abs_x <= (have_left ? edge_abs_x[1] : 8'd0) + magnitude(first_mvd_x);
                            neighbor_abs_y <= (have_left ? edge_abs_y[1] : 8'd0) + magnitude(first_mvd_y);
                            active_partition <= 2;
                            phase <= WORKER_START;
                        end else begin
                            out_error <= worker_error;
                            phase <= OUTPUT;
                        end
                    end else begin""")
    text = change(text, "(out_split_8x16 || out_split_16x8) && !worker_error", "(out_split_8x16 || out_split_16x8 || out_split_8x8) && !worker_error")
    text = change(text, "second_partition <= 1;", "active_partition <= 1;")
    target = work / f"{MOTION}.sv"
    target.write_text(text)
    return target


def stage_entropy(source, work):
    text = source.read_text().replace("pb_p_row_replay_top", ENTROPY, 1)
    text = change(text, "    output logic mvd_split_8x16, mvd_split_16x8,", "    output logic mvd_split_8x16, mvd_split_16x8, mvd_split_8x8,\n" + MVD_PORTS.rstrip())
    marker = "    output logic [11:0]  sub_counts, sub_modes,"
    text = change(text, marker, marker + "\n    output logic sub_context_commit,\n    output logic [8:0] sub_context_index,")
    text = change(text, "    assign mvd_start =", """    logic rectangular_motion_start, grid_motion_start;
    assign sub_context_commit = sub_active && sub_update_valid && update_ready;
    assign sub_context_index = sub_update_index;
    assign grid_motion_start = sub_valid && sub_ready && mvd_in_ready && !sub_error && sub_types == 0 &&
                               sub_widths == 16'h8888 && sub_heights == 16'h8888 &&
                               sub_counts == 12'h249 && sub_modes == 12'h249;
    assign mvd_start = rectangular_motion_start || grid_motion_start;
    assign rectangular_motion_start =""")
    text = change(text, "if (sub_valid && sub_ready) sub_active <= 0;", "if (sub_valid && sub_ready && mvd_in_ready) sub_active <= 0;")
    text = change(text, ".result_ready(sub_ready),", ".result_ready(sub_ready && mvd_in_ready),")
    text = change(text, "avc_cabac_p_row_motion motion_difference", f"{MOTION} motion_difference")
    text = change(text, ".split_16x8(result_parts == 2 && result_part_height == 8), .left_available,",
                  ".split_16x8(result_parts == 2 && result_part_height == 8), .split_8x8(grid_motion_start), .left_available,")
    text = change(text, ".second_mv_x(right_mv_x), .second_mv_y(right_mv_y)\n", """.second_mv_x(right_mv_x), .second_mv_y(right_mv_y),
        .out_split_8x8(mvd_split_8x8), .third_mvd_x, .third_mvd_y, .third_mv_x, .third_mv_y,
        .fourth_mvd_x, .fourth_mvd_y, .fourth_mv_x, .fourth_mv_y
""")
    target = work / f"{ENTROPY}.sv"
    target.write_text(text)
    return target


def stage_predictor(source, work):
    text = source.read_text().replace("avc_uhd_inter_p_row_predict", PREDICTOR, 1)
    text = change(text, "    input  logic split_8x16, split_16x8,", "    input  logic split_8x16, split_16x8, split_8x8,")
    marker = "    input  logic signed [15:0] mv_x_qpel, mv_y_qpel, right_mv_x_qpel, right_mv_y_qpel,"
    text = change(text, marker, marker + "\n    input  logic signed [15:0] third_mv_x, third_mv_y, fourth_mv_x, fourth_mv_y,")
    text = change(text, "logic saved_split, split_horizontal, luma, second_partition,",
                  "logic saved_split, split_horizontal, saved_grid, luma, second_partition, bottom, right,")
    marker = "    logic signed [15:0] left_mv_x, left_mv_y, right_mv_x, right_mv_y, motion_x, motion_y;"
    text = change(text, marker, marker + "\n    logic signed [15:0] third_x, third_y, fourth_x, fourth_y;")
    text = change(text, """    assign second_partition = saved_split && (split_horizontal ? (luma ? out_y[3] : out_y[2]) :
                                                               (luma ? out_x[3] : out_x[2]));
    assign motion_x = second_partition ? right_mv_x : left_mv_x;
    assign motion_y = second_partition ? right_mv_y : left_mv_y;""", """    assign bottom = luma ? out_y[3] : out_y[2];
    assign right = luma ? out_x[3] : out_x[2];
    assign second_partition = saved_split && (split_horizontal ? bottom : right);
    assign motion_x = saved_grid && bottom ? (right ? fourth_x : third_x) : (second_partition ? right_mv_x : left_mv_x);
    assign motion_y = saved_grid && bottom ? (right ? fourth_y : third_y) : (second_partition ? right_mv_y : left_mv_y);""")
    text = change(text, "{saved_x, saved_y, saved_split, split_horizontal} <= {origin_x, origin_y, split_8x16 || split_16x8, split_16x8};",
                  "{saved_x, saved_y, saved_split, split_horizontal, saved_grid} <=\n"
                  "                    {origin_x, origin_y, split_8x16 || split_16x8 || split_8x8, split_16x8, split_8x8};\n"
                  "                {third_x, third_y, fourth_x, fourth_y} <= {third_mv_x, third_mv_y, fourth_mv_x, fourth_mv_y};")
    target = work / f"{PREDICTOR}.sv"
    target.write_text(text)
    return target


def stage_top(source, work):
    text = source.read_text().replace("sony_p_row_tb", TOP, 1)
    text = text.replace("pb_p_row_replay_top", ENTROPY, 1).replace("avc_uhd_inter_p_row_predict", PREDICTOR, 1)
    text = change(text, "    output logic mvd_split_8x16, mvd_split_16x8,", "    output logic mvd_split_8x16, mvd_split_16x8, mvd_split_8x8,\n" + MVD_PORTS.rstrip())
    marker = "    output logic [5:0] result_mb_type,"
    text = change(text, marker, marker + "\n    output logic sub_valid, sub_error, sub_context_commit,\n"
                                "    output logic [8:0] sub_context_index,\n"
                                "    output logic [15:0] sub_types, sub_widths, sub_heights,\n"
                                "    output logic [11:0] sub_modes, sub_counts,")
    marker = "        .mvd_split_8x16, .mvd_split_16x8, .right_mvd_x, .right_mvd_y, .right_mv_x, .right_mv_y,"
    text = change(text, marker, marker + "\n        .mvd_split_8x8, .third_mvd_x, .third_mvd_y, .third_mv_x, .third_mv_y,\n"
                                        "        .fourth_mvd_x, .fourth_mvd_y, .fourth_mv_x, .fourth_mv_y,")
    text = change(text, """        .result_part_mode1(), .sub_enable(1'b0), .sub_valid(), .sub_ready(1'b0), .sub_address(), .sub_error(),
        .sub_types(), .sub_widths(), .sub_heights(), .sub_counts(), .sub_modes(),""", """        .result_part_mode1(), .sub_enable(1'b1), .sub_valid, .sub_ready(1'b1), .sub_address(), .sub_error,
        .sub_types, .sub_widths, .sub_heights, .sub_counts, .sub_modes, .sub_context_commit, .sub_context_index,""")
    marker = ".split_16x8(mvd_split_16x8),"
    text = change(text, marker, marker + " .split_8x8(mvd_split_8x8),\n        .third_mv_x, .third_mv_y, .fourth_mv_x, .fourth_mv_y,")
    target = work / f"{TOP}.sv"
    target.write_text(text)
    return target


def stage_driver(source, work):
    text = source.read_text().replace("Vsony_p_row_tb", f"V{TOP}")
    marker = "    int right_dx, right_dy, right_mv_x, right_mv_y;"
    text = change(text, marker, marker + "\n    int third_dx, third_dy, third_mv_x, third_mv_y;\n    int fourth_dx, fourth_dy, fourth_mv_x, fourth_mv_y;")
    marker = "    input >> test_case.right_dx >> test_case.right_dy >> test_case.right_mv_x >> test_case.right_mv_y;\n"
    text = change(text, marker, marker + "    input >> test_case.third_dx >> test_case.third_dy >> test_case.third_mv_x >> test_case.third_mv_y;\n"
                                        "    input >> test_case.fourth_dx >> test_case.fourth_dy >> test_case.fourth_mv_x >> test_case.fourth_mv_y;\n")
    text = change(text, """    const bool right = (sample.mb_type == 2 && x >= mb_size / 2) || (sample.mb_type == 1 && y >= mb_size / 2);
    const int mv_x = right ? sample.right_mv_x : sample.mv_x;
    const int mv_y = right ? sample.right_mv_y : sample.mv_y;""", """    const bool right = x >= mb_size / 2;
    const bool bottom = y >= mb_size / 2;
    const unsigned part = sample.mb_type == 3 ? 2*bottom + right :
                          ((sample.mb_type == 2 && right) || (sample.mb_type == 1 && bottom));
    const std::array<int, 4> horizontal{sample.mv_x, sample.right_mv_x, sample.third_mv_x, sample.fourth_mv_x};
    const std::array<int, 4> vertical{sample.mv_y, sample.right_mv_y, sample.third_mv_y, sample.fourth_mv_y};
    const int mv_x = horizontal[part], mv_y = vertical[part];""")
    marker = f"    V{TOP} dut;\n"
    text = change(text, marker, marker + "    uint64_t model_cycles = 0;\n")
    marker = "    void tick() {\n"
    text = change(text, marker, marker + "        ++model_cycles;\n")
    text = change(text, "    Predictor() {", "    uint64_t cycles() const { return model_cycles; }\n\n    Predictor() {")
    marker = "        unsigned commit = 0;\n"
    text = change(text, marker, marker + "        unsigned sub_commits = 0;\n        bool sub_seen = false;\n")
    marker = "            if (dut.mvd_context_commit) {"
    text = change(text, marker, """            if (dut.sub_context_commit) {
                check(sample.mb_type == 3 && dut.sub_context_index == 21, "unexpected P subtype context update");
                ++sub_commits;
            }
            if (dut.sub_valid) {
                check(!sub_seen && sample.mb_type == 3 && !dut.sub_error && dut.sub_types == 0 &&
                      dut.sub_widths == 0x8888 && dut.sub_heights == 0x8888 &&
                      dut.sub_modes == 0x249 && dut.sub_counts == 0x249, "original P_8x8 subtype geometry differs");
                sub_seen = true;
            }
""" + marker)
    marker = "        const auto right_partition_matches = [&]() {\n"
    text = change(text, marker, """        const unsigned expected_sub_commits = sample.mb_type == 3 ? 4 : 0;
        check(sub_commits == expected_sub_commits && sub_seen == (sample.mb_type == 3), "subtype retirement differs");
""" + marker)
    marker = "                   int16_t(dut.right_mv_y) == sample.right_mv_y;"
    text = change(text, marker, """                   int16_t(dut.right_mv_y) == sample.right_mv_y && dut.mvd_split_8x8 == (sample.mb_type == 3) &&
                   int16_t(dut.third_mvd_x) == sample.third_dx && int16_t(dut.third_mvd_y) == sample.third_dy &&
                   int16_t(dut.third_mv_x) == sample.third_mv_x && int16_t(dut.third_mv_y) == sample.third_mv_y &&
                   int16_t(dut.fourth_mvd_x) == sample.fourth_dx && int16_t(dut.fourth_mvd_y) == sample.fourth_dy &&
                   int16_t(dut.fourth_mv_x) == sample.fourth_mv_x && int16_t(dut.fourth_mv_y) == sample.fourth_mv_y;""")
    text = text.replace("prior_commits + sample.mvd_updates.size() + 4", "prior_commits + sample.mvd_updates.size() + 4 + (sample.mb_type == 3 ? 4 : 0)")
    marker = "            const auto result = dut.predict(reference, sample, gap);"
    text = change(text, marker, "            const auto start_cycle = dut.cycles();\n" + marker)
    marker = "            std::cout << '\\n';"
    text = change(text, marker, "            std::cout << ' ' << dut.cycles() - start_cycle << '\\n';")
    target = work / f"{TOP}.cpp"
    target.write_text(text)
    return target
