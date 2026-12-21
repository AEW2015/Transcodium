"""Skip uncoded chroma transforms and trailing zero luma scales in the native P replay."""

from stage_mvd_replay import change


def stage_chroma(source_path, work):
    source = change(source_path.read_text(), "module avc_uhd_i16_chroma_reconstruct (",
                    "module avc_uhd_p_sparse_chroma_reconstruct (")
    source = change(source, "    input  logic in_error,\n", "    input  logic in_error, in_coded,\n")
    source = change(source, "    output logic out_last, out_error\n",
                    "    output logic out_last, out_error, ac_bypass,\n    output logic [1:0] dc_skips\n")
    source = change(source, "    logic is_dc, plane, failed;\n", """    logic is_dc, plane, failed;
    logic dc_only, skip_dc, skip_ac, have_weights;
    logic signed [15:0] saved_dc;
    logic [127:0] dc_pixels;

    function automatic logic [7:0] with_dc(input logic signed [15:0] dc_level, input logic [7:0] predictor);
        logic signed [16:0] rounded, adjusted;
        rounded = (17'(dc_level) + 17'sd32) >>> 6;
        adjusted = rounded + 17'($signed({1'b0, predictor}));
        if (adjusted < 0) return 0;
        if (adjusted > 255) return 255;
        return adjusted[7:0];
    endfunction

    always_comb begin
        have_weights = 1;
        for (int i = 0; i < 16; ++i) have_weights &= active_weights[8*i+:8] != 0;
    end

    for (genvar i = 0; i < 16; ++i) begin : dc_merge
        assign dc_pixels[8*i+:8] = with_dc(saved_dc, saved_prediction[8*i+:8]);
    end
""")
    source = change(source, "    assign in_ready = !reset && phase == INPUT_BLOCK && (!is_dc || dc_ready || in_error);",
                    """    assign skip_dc = is_dc && !in_coded && active_qp <= 51 && active_weights[7:0] != 0;
    assign skip_ac = !is_dc && !in_coded && active_qp <= 51 && have_weights;
    assign in_ready = !reset && phase == INPUT_BLOCK && (!is_dc || skip_dc || dc_ready || in_error);
    assign dc_skips = in_valid && in_ready && !in_error && skip_dc ? (2'b01 << plane) : 2'b00;
    assign ac_bypass = !reset && phase == OUTPUT_PIXELS && dc_only && !failed;""")
    source = change(source, "(recon_valid || failed);", "(recon_valid || dc_only || failed);")
    source = change(source, "    assign pixels = failed ? '0 : reconstructed;", "    assign pixels = failed ? '0 : dc_only ? dc_pixels : reconstructed;")
    source = change(source, "in_valid && phase == INPUT_BLOCK && is_dc && !in_error)",
                    "in_valid && phase == INPUT_BLOCK && is_dc && !skip_dc && !in_error)")
    source = change(source, ".out_ready(phase == OUTPUT_PIXELS && out_ready), .reconstructed",
                    ".out_ready(phase == OUTPUT_PIXELS && !dc_only && out_ready), .reconstructed")
    source = change(source, "                    failed <= 0;\n                    phase <= INPUT_BLOCK;",
                    "                    failed <= 0;\n                    dc_only <= 0;\n                    phase <= INPUT_BLOCK;")
    source = change(source, """                    end else if (is_dc) begin
                        phase <= DC;
                    end else begin
""", """                    end else if (skip_dc) begin
                        for (int i = 0; i < 4; ++i) dc_values[{plane, 2'(i)}] <= '0;
                        index <= index + 4'd1;
                    end else if (is_dc) begin
                        phase <= DC;
                    end else if (skip_ac) begin
                        saved_dc <= dc_values[out_index];
                        saved_prediction <= prediction;
                        dc_only <= 1;
                        phase <= OUTPUT_PIXELS;
                    end else begin
                        dc_only <= 0;
""")
    source = change(source, "                OUTPUT_PIXELS: if (out_valid && out_ready) begin\n",
                    "                OUTPUT_PIXELS: if (out_valid && out_ready) begin\n                    dc_only <= 0;\n")
    path = work / "avc_uhd_p_sparse_chroma_reconstruct.sv"
    path.write_text(source)
    return path


def stage_worker(path):
    source = path.read_text()
    source = change(source, "    output logic out_last, out_error, luma8_prediction_copy\n", """    output logic out_last, out_error, luma8_prediction_copy,
    output logic luma8_scale_issue, chroma_ac_bypass,
    output logic [1:0] chroma_dc_skips
""")
    source = change(source, "    logic [3:0] luma8_coded;\n", """    logic [3:0] luma8_coded;
    logic [9:0] chroma_coded;
    logic [6:0] luma8_limit[4], luma8_active_limit;
    logic luma8_issue_valid, valid_luma_weights;

    function automatic logic [6:0] active_luma_prefix(input logic [1023:0] levels);
        logic [6:0] last;
        last = 7'd1;
        for (int row = 0; row < 8; ++row) begin
            logic [3:0] row_length;
            row_length = 0;
            for (int col = 0; col < 8; ++col)
                if (levels[16*(row*8+col)+:16] != '0) row_length = 4'(col + 1);
            if (row_length != 0) last = 7'(8*row) + 7'(row_length);
        end
        return last;
    endfunction

    always_comb begin
        valid_luma_weights = 1;
        for (int i = 0; i < 64; ++i) valid_luma_weights &= saved_luma_weights[8*i+:8] != 0;
    end

    assign luma8_active_limit = valid_luma_weights ? luma8_limit[luma_index] : 7'd64;
    assign luma8_issue_valid = phase == Y_SCALE && scale_in < luma8_active_limit;
    assign luma8_scale_issue = luma8_issue_valid && scale_ready;
""")
    source = change(source, ".in_valid(phase == Y_SCALE && !scale_in[6]),", ".in_valid(luma8_issue_valid),")
    source = change(source, "    avc_uhd_i16_chroma_reconstruct chroma (", "    avc_uhd_p_sparse_chroma_reconstruct chroma (")
    source = change(source, ".in_error(1'b0), .in_levels(chroma_levels[chroma_in_index]), .prediction(chroma_prediction),",
                    ".in_error(1'b0), .in_coded(chroma_coded[chroma_in_index]),\n"
                    "        .in_levels(chroma_levels[chroma_in_index]), .prediction(chroma_prediction),")
    source = change(source, ".pixels(chroma_pixels), .out_last(chroma_last), .out_error(chroma_error)\n",
                    ".pixels(chroma_pixels), .out_last(chroma_last), .out_error(chroma_error),\n"
                    "        .ac_bypass(chroma_ac_bypass), .dc_skips(chroma_dc_skips)\n")
    source = change(source, "                luma8_coded <= '0;\n", "                luma8_coded <= '0;\n                chroma_coded <= '0;\n")
    source = change(source, """                    if (coefficient_index >= chroma_first)
                        chroma_levels[4'(coefficient_index - chroma_first)] <= coefficient_levels[255:0];
                    else if (coded_luma4)
""", """                    if (coefficient_index >= chroma_first) begin
                        chroma_levels[4'(coefficient_index - chroma_first)] <= coefficient_levels[255:0];
                        chroma_coded[4'(coefficient_index - chroma_first)] <= coefficient_coded;
                    end else if (coded_luma4)
""")
    source = change(source, "                        luma8_coded[coefficient_index[1:0]] <= coefficient_coded;\n",
                    "                        luma8_coded[coefficient_index[1:0]] <= coefficient_coded;\n"
                    "                        luma8_limit[coefficient_index[1:0]] <= active_luma_prefix(coefficient_levels);\n")
    source = change(source, "                    scale_out <= 0;\n                    phase <= collect_failed",
                    "                    scale_out <= 0;\n                    scaled_levels <= '0;\n                    phase <= collect_failed")
    source = change(source, "                if (!scale_in[6] && scale_ready) scale_in <= scale_in + 1'b1;",
                    "                if (luma8_scale_issue) scale_in <= scale_in + 1'b1;")
    source = change(source, "                    else if (scale_out == 63) phase <= Y_TRANSFORM;",
                    "                    else if ({1'b0, scale_out} + 7'd1 == luma8_active_limit) phase <= Y_TRANSFORM;")
    source = change(source, "                scale_out <= 0;\n                phase <= luma_index == 3 ? CHROMA_START",
                    "                scale_out <= 0;\n                scaled_levels <= '0;\n                phase <= luma_index == 3 ? CHROMA_START")
    path.write_text(source)


def stage_top(path):
    source = path.read_text()
    source = change(source, "    output logic         recon_last, recon_error, luma8_prediction_copy,\n",
                    "    output logic         recon_last, recon_error, luma8_prediction_copy, luma8_scale_issue, chroma_ac_bypass,\n"
                    "    output logic [1:0]   chroma_dc_skips,\n")
    source = change(source, ".out_last(recon_last), .out_error(recon_error), .luma8_prediction_copy\n",
                    ".out_last(recon_last), .out_error(recon_error), .luma8_prediction_copy,\n"
                    "        .luma8_scale_issue, .chroma_ac_bypass, .chroma_dc_skips\n")
    path.write_text(source)


def stage_driver(path):
    source = path.read_text()
    source = change(source, "    unsigned maximum_reference_beats = 0, luma8_copies = 0;\n",
                    "    unsigned maximum_reference_beats = 0, luma8_copies = 0;\n"
                    "    std::array<unsigned, 3> residual_savings{};\n")
    source = change(source, "    unsigned copied_luma8() const { return luma8_copies; }\n",
                    "    unsigned copied_luma8() const { return luma8_copies; }\n"
                    "    const auto& sparse_totals() const { return residual_savings; }\n")
    source = change(source, "        unsigned fetches = 0, pos = 0;\n",
                    "        unsigned fetches = 0, pos = 0, luma_scale_steps = 0, dc_skipped = 0;\n")
    source = change(source, '            check(!dut.slice_error, "original slice feeder reported a framing or exhaustion error");\n',
                    """            luma_scale_steps += dut.luma8_scale_issue;
            if (dut.chroma_dc_skips) {
                check((dut.chroma_dc_skips & dc_skipped) == 0, "duplicate uncoded chroma DC retirement");
                dc_skipped |= dut.chroma_dc_skips;
            }
            check(!dut.slice_error, "original slice feeder reported a framing or exhaustion error");
""")
    source = change(source, """                if (dut.recon_ready) {
                    luma8_copies += dut.luma8_prediction_copy;
                    ++reconstructed;
                }
""", """                const bool expected_chroma = reconstructed >= 4 &&
                    !sample.blocks[sample.blocks.size() - 8 + reconstructed - 4].coded;
                check(dut.chroma_ac_bypass == expected_chroma, "chroma AC bypass differs from original block flag");
                if (dut.recon_ready) {
                    luma8_copies += dut.luma8_prediction_copy;
                    residual_savings[2] += dut.chroma_ac_bypass;
                    ++reconstructed;
                }
""")
    marker = '        check(pending.empty(), "reference beat survived macroblock retirement");\n'
    source = change(source, marker, """        unsigned expected_steps = 0, original_steps = 0;
        if (sample.blocks.size() == 14) {
            for (unsigned block = 0; block < 4; ++block) {
                if (!sample.blocks[block].coded) continue;
                unsigned active = 1;
                for (unsigned i = 0; i < 64; ++i)
                    if (sample.blocks[block].levels[i]) active = i + 1;
                expected_steps += active;
                original_steps += 64;
            }
        }
        unsigned expected_dc = 0;
        for (unsigned plane = 0; plane < 2; ++plane)
            if (!sample.blocks[sample.blocks.size() - 10 + plane].coded) expected_dc |= 1u << plane;
        check(luma_scale_steps == expected_steps && dc_skipped == expected_dc,
              "sparse luma scale or uncoded chroma DC count differs from native levels");
        residual_savings[0] += original_steps - luma_scale_steps;
        residual_savings[1] += (dc_skipped & 1u) + (dc_skipped >> 1);
""" + marker)
    source = change(source, "    unsigned prior_copies = 0;\n", "    unsigned prior_copies = 0;\n    std::array<unsigned, 3> prior_sparse{};\n")
    source = change(source, "                prior_cycles = dut.cycles();\n", """                std::cerr << "VCL_RESIDUAL " << sample.x;
                for (unsigned i = 0; i < prior_sparse.size(); ++i) {
                    const auto current = dut.sparse_totals()[i];
                    std::cerr << ' ' << current - prior_sparse[i];
                    prior_sparse[i] = current;
                }
                std::cerr << '\\n';
                prior_cycles = dut.cycles();
""")
    path.write_text(source)
