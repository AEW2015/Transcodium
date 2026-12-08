"""Join the native inter 4x4 CABAC and reconstruction workers to the sealed raster path."""

from stage_mvd_replay import change


PORTS = """    output logic luma_transform4,
    output logic [3:0] left_luma4_coded, top_luma4_coded,
"""


def stage_tail(path):
    source = path.read_text()
    marker = "    input logic [3:0] top_chroma_ac_coded,\n"
    source = change(source, marker, marker + "    input logic [3:0] left_luma4_coded, top_luma4_coded,\n"
                    "    output logic luma_transform4,\n")
    source = change(source, "    output logic [3:0] block_index,", "    output logic [4:0] block_index,")
    source = change(source, "(saved_skip || (!header_error && (transform_8x8 || luma_pattern == 0)))",
                    "(saved_skip || !header_error)")
    marker = "    assign block_valid = phase == RESIDUAL && residual_valid;\n"
    source = change(source, marker, "    assign luma_transform4 = !transform_8x8 && luma_pattern != 0;\n" + marker)
    begin = source.index("    // Unavailable inter neighbors")
    end = source.index("    always_ff @(posedge clk) begin", begin)
    source = source[:begin] + """    logic [1:0] ready, request, response_ready, valid, coded, last, error;
    logic [1:0] mode[2];
    logic [8:0] context_index[2];
    logic [3:0] index8;
    logic [4:0] index4;
    logic [63:0] masks[2];
    logic [1023:0] levels[2];

    assign residual_in_ready = &ready;
    assign residual_request = request[luma_transform4];
    assign residual_mode = mode[luma_transform4];
    assign residual_context = context_index[luma_transform4];
    assign residual_response = response_ready[luma_transform4];
    assign residual_valid = valid[luma_transform4];
    assign block_index = luma_transform4 ? index4 : {1'b0, index8};
    assign block_coded = coded[luma_transform4];
    assign block_significant = masks[luma_transform4];
    assign block_levels = levels[luma_transform4];
    assign residual_last = last[luma_transform4];
    assign residual_error = error[luma_transform4];

    // Effective inter neighbor flags already account for unavailable positions.
    avc_cabac_i8_macroblock420 residual8 (
        .clk, .rst, .start_valid(header_start_residual && !luma_transform4), .start_ready(ready[0]),
        .luma_pattern, .chroma_pattern, .left_available(1'b1), .left_pcm(1'b0), .top_available(1'b1), .top_pcm(1'b0),
        .left_chroma_dc_coded, .top_chroma_dc_coded, .left_chroma_ac_coded, .top_chroma_ac_coded,
        .bin_req_valid(request[0]), .bin_req_ready(phase == RESIDUAL && !luma_transform4 && bin_req_ready),
        .bin_req_mode(mode[0]), .bin_req_context(context_index[0]),
        .bin_rsp_valid(phase == RESIDUAL && !luma_transform4 && bin_rsp_valid),
        .bin_rsp_ready(response_ready[0]), .bin_rsp_value, .bin_rsp_error,
        .block_valid(valid[0]), .block_ready(phase == RESIDUAL && !luma_transform4 && block_ready),
        .block_index(index8), .block_coded(coded[0]), .block_significant(masks[0]), .block_levels(levels[0]),
        .block_last(last[0]), .block_error(error[0])
    );

    avc_cabac_inter4_macroblock420 residual4 (
        .clk, .rst, .start_valid(header_start_residual && luma_transform4), .start_ready(ready[1]),
        .luma_pattern, .left_luma_coded(left_luma4_coded), .top_luma_coded(top_luma4_coded), .chroma_pattern,
        .left_chroma_dc_coded, .top_chroma_dc_coded, .left_chroma_ac_coded, .top_chroma_ac_coded,
        .bin_req_valid(request[1]), .bin_req_ready(phase == RESIDUAL && luma_transform4 && bin_req_ready),
        .bin_req_mode(mode[1]), .bin_req_context(context_index[1]),
        .bin_rsp_valid(phase == RESIDUAL && luma_transform4 && bin_rsp_valid),
        .bin_rsp_ready(response_ready[1]), .bin_rsp_value, .bin_rsp_error,
        .block_valid(valid[1]), .block_ready(phase == RESIDUAL && luma_transform4 && block_ready),
        .block_index(index4), .block_coded(coded[1]), .block_significant(masks[1]), .block_levels(levels[1]),
        .block_last(last[1]), .block_error(error[1])
    );

""" + source[end:]
    path.write_text(source)


def stage_entropy(path):
    source = path.read_text()
    source = change(source, "    output logic [3:0]   block_index,", "    output logic [4:0]   block_index,")
    marker = "    output logic [15:0] macroblock_address,\n"
    source = change(source, marker, marker + PORTS)
    marker = "    avc_uhd_p_raster_syntax_state neighbors (\n"
    source = change(source, marker, """    avc_uhd_p_raster_luma_flags luma_flags (
        .clk, .reset(rst), .new_slice(event_valid && event_ready), .begin_mb(mb_valid && mb_ready),
        .commit_mb(commit_intra || (end_valid && end_ready && !end_error && !end_of_slice)),
        .mb_x(macroblock_x), .left_available, .top_available,
        .header_valid((intra_header && intra_header_ready) || (header_valid && header_ready)),
        .detailed_header(!intra_active && luma_transform4),
        .right_pattern(intra_active ? {intra_luma_pattern[3], intra_luma_pattern[1]} : {luma_pattern[3], luma_pattern[1]}),
        .bottom_pattern(intra_active ? intra_luma_pattern[3:2] : luma_pattern[3:2]),
        .luma_block_valid(!intra_active && block_valid && block_ready && luma_transform4 && block_index < 16),
        .luma_block_index(block_index[3:0]), .luma_block_coded(block_coded),
        .left_coded(left_luma4_coded), .top_coded(top_luma4_coded)
    );

""" + marker)
    source = change(source, "        .coefficient_valid((intra_block && intra_block_ready) || (block_valid && block_ready)),\n"
                            "        .coefficient_index(intra_active ? intra_block_index : block_index),",
                    "        .coefficient_valid((intra_block && intra_block_ready) ||\n"
                    "                           (block_valid && block_ready && (!luma_transform4 || block_index >= 16))),\n"
                    "        .coefficient_index(intra_active ? intra_block_index :\n"
                    "                           (luma_transform4 ? 4'(block_index - 5'd12) : block_index[3:0])),")
    marker = "        .left_luma_right_edge, .left_chroma_pattern, .left_chroma_dc_coded, .left_chroma_ac_coded,\n"
    source = change(source, marker, marker + "        .left_luma4_coded, .top_luma4_coded, .luma_transform4,\n")
    path.write_text(source)


def stage_top(path):
    source = path.read_text()
    source = change(source, "    output logic [3:0]   block_index,", "    output logic [4:0]   block_index,")
    marker = "    output logic [15:0] macroblock_address,\n"
    source = change(source, marker, marker + PORTS + "    input logic [127:0] luma4_weights,\n")
    marker = "    pb_p_raster_replay_top entropy (\n"
    source = change(source, marker, marker + "        .luma_transform4, .left_luma4_coded, .top_luma4_coded,\n")
    source = change(source, ".start_ready(recon_start_ready), .luma_weights, .cb_weights, .cr_weights, .cb_offset, .cr_offset,",
                    ".start_ready(recon_start_ready), .luma_weights, .luma4_weights, .cb_weights, .cr_weights, .cb_offset, .cr_offset,")
    source = change(source, ".header_valid(header_valid && header_ready), .header_ready(recon_header_ready), .qp,",
                    ".header_valid(header_valid && header_ready), .header_ready(recon_header_ready), .qp, .luma_transform4,")
    path.write_text(source)


def stage_reconstruction(path, work):
    source = path.read_text()
    source = change(source, "    input  logic [511:0] luma_weights,\n",
                    "    input  logic [511:0] luma_weights,\n    input  logic [127:0] luma4_weights,\n")
    source = change(source, "    input  logic [5:0] qp,\n", "    input  logic [5:0] qp,\n    input  logic luma_transform4,\n")
    source = change(source, "    input  logic [3:0] coefficient_index,", "    input  logic [4:0] coefficient_index,")
    source = change(source, "Y_OUTPUT, CHROMA_START", "Y_OUTPUT, Y4_START, Y4_OUTPUT, CHROMA_START")
    source = change(source, "    logic [3:0] next_coefficient;\n", """    logic [4:0] next_coefficient, expected_coefficients, chroma_first;
    logic coded_luma4, luma4_ready, luma4_valid, luma4_error;
    logic [127:0] saved_luma4_weights;
    logic [4095:0] luma4_levels;
    logic [2047:0] luma4_prediction;
    logic [511:0] luma4_pixels;
    logic [1:0] luma4_index;
""")
    source = change(source, "(phase == Y_OUTPUT && luma_valid) || (phase == CHROMA && chroma_valid)",
                    "(phase == Y_OUTPUT && luma_valid) || (phase == Y4_OUTPUT && luma4_valid) || (phase == CHROMA && chroma_valid)")
    source = change(source, "4'd4 + 4'(chroma_out_index) : {2'b0, luma_index}",
                    "4'd4 + 4'(chroma_out_index) : {2'b0, phase == Y4_OUTPUT ? luma4_index : luma_index}")
    source = change(source, "phase == FAILED ? '0 : luma_pixels",
                    "phase == FAILED ? '0 : phase == Y4_OUTPUT ? luma4_pixels : luma_pixels")
    source = change(source, "assign out_last = phase == FAILED || (phase == CHROMA && chroma_last);",
                    "assign out_last = phase == FAILED || (phase == Y4_OUTPUT && luma4_error) || (phase == CHROMA && chroma_last);")
    source = change(source, "assign out_error = phase == FAILED || (phase == CHROMA && chroma_error);",
                    "assign out_error = phase == FAILED || (phase == Y4_OUTPUT && luma4_error) || (phase == CHROMA && chroma_error);")
    source = change(source, "(coefficient_index != next_coefficient || next_coefficient == 14);",
                    "(coefficient_index != next_coefficient || next_coefficient == expected_coefficients);\n"
                    "    assign expected_coefficients = coded_luma4 ? 5'd26 : 5'd14;\n"
                    "    assign chroma_first = coded_luma4 ? 5'd16 : 5'd4;")
    marker = "    avc_uhd_i16_chroma_reconstruct chroma (\n"
    source = change(source, marker, """    for (genvar sample = 0; sample < 256; sample++) begin : pack_luma_prediction
        assign luma4_prediction[8*sample+:8] = prediction_y_pixels[sample];
    end
    avc_uhd_inter_luma4_chunks luma4 (
        .clk, .reset(reset_workers), .start_valid(phase == Y4_START), .start_ready(luma4_ready),
        .qp(saved_qp), .weights(saved_luma4_weights), .levels(luma4_levels), .prediction(luma4_prediction),
        .out_valid(luma4_valid), .out_ready(phase == Y4_OUTPUT && out_ready), .out_index(luma4_index),
        .pixels(luma4_pixels), .out_error(luma4_error)
    );
""" + marker)
    marker = "                next_coefficient <= 0;\n"
    source = change(source, marker, marker + "                coded_luma4 <= 0;\n                saved_luma4_weights <= luma4_weights;\n")
    marker = "                    saved_qp <= qp;\n"
    source = change(source, marker, marker + "                    coded_luma4 <= luma_transform4;\n")
    source = change(source, """                    if (coefficient_index < 4)
                        luma_levels[coefficient_index[1:0]] <= coefficient_levels;
                    else
                        chroma_levels[coefficient_index - 4'd4] <= coefficient_levels[255:0];""", """                    if (coefficient_index >= chroma_first)
                        chroma_levels[4'(coefficient_index - chroma_first)] <= coefficient_levels[255:0];
                    else if (coded_luma4)
                        luma4_levels[256*coefficient_index[3:0]+:256] <= coefficient_levels[255:0];
                    else
                        luma_levels[coefficient_index[1:0]] <= coefficient_levels;""")
    source = change(source, "(next_coefficient != 14 && !(next_coefficient == 13 && coefficient_arrival))",
                    "(next_coefficient != expected_coefficients &&\n"
                    "                    !(next_coefficient == expected_coefficients - 1'b1 && coefficient_arrival))")
    source = change(source, "phase <= collect_failed ? FAILED : Y_SCALE;",
                    "phase <= collect_failed ? FAILED : coded_luma4 ? Y4_START : Y_SCALE;")
    marker = "            CHROMA_START: if (chroma_start_ready) begin\n"
    source = change(source, marker, """            Y4_START: if (luma4_ready) phase <= Y4_OUTPUT;
            Y4_OUTPUT: if (out_valid && out_ready) begin
                if (luma4_error) phase <= IDLE;
                else if (luma4_index == 3) phase <= CHROMA_START;
            end
""" + marker)
    result = work / path.name
    result.write_text(source)
    return result


def stage_driver(work):
    path = work / "sony_p_raster_tb.cpp"
    source = path.read_text()
    cutoff = source.index("struct IntraCase")
    before, after = source[:cutoff], source[cutoff:]
    before = change(before, "    std::array<Block, 14> blocks{};", "    std::vector<Block> blocks;")
    before = change(before, "    std::array<uint8_t, 16> cb_weights{}, cr_weights{};",
                    "    std::array<uint8_t, 16> luma4_weights{}, cb_weights{}, cr_weights{};")
    before = change(before, "    read_bytes(test_case.luma_weights);\n",
                    "    read_bytes(test_case.luma_weights);\n    read_bytes(test_case.luma4_weights);\n")
    before = change(before, "    for (auto& block : test_case.blocks) {\n",
                    "    test_case.blocks.resize(!test_case.transform && (test_case.cbp & 15) ? 26 : 14);\n"
                    "    for (auto& block : test_case.blocks) {\n")
    source = before + after
    source = change(source, "            dut.reset = sample.x == 0;\n", "            dut.reset = 1;\n")
    source = change(source, "            drive_weights(dut.luma_weights, sample.luma_weights);\n",
                    "            drive_weights(dut.luma_weights, sample.luma_weights);\n"
                    "            drive_weights(dut.luma4_weights, sample.luma4_weights);\n")
    source = change(source, "        verify_intra_publication(sample.x);\n", "")
    marker = "                if (dut.header_ready) header_seen = true;\n"
    source = change(source, marker, """                check(dut.luma_transform4 == (!sample.transform && (sample.cbp & 15)),
                      "inter luma transform worker selection differs");
                if (sample.x == 8674) {
                    check(dut.left_luma4_coded == 0 && dut.top_luma4_coded == 15,
                          "effective 4x4 CBF edge metadata differs");
                }
""" + marker)
    source = change(source, "        check(blocks == 14 && header_seen && end_seen",
                    "        check(blocks == sample.blocks.size() && header_seen && end_seen")
    start = source.index("int main(int argc, char** argv) try {")
    source = source[:start] + r"""
int main(int argc, char** argv) try {
    check(argc == 4, "expected native I420 reference, inter vectors, and stall count");
    const auto reference = frames(argv[1]);
    std::ifstream input(argv[2]);
    check(bool(input), "could not open native VCL vectors");
    const unsigned gap = std::stoul(argv[3]);
    Predictor dut;
    NativeCase sample;
    while (read_case(input, sample)) {
        try {
            const auto start = dut.cycles();
            const auto result = dut.predict(reference, sample, gap);
            std::cout << sample.au << ' ' << sample.x << ' ' << sample.expected.size() << ' ' << sample.mvd_updates.size();
            for (unsigned value : result) std::cout << ' ' << value;
            std::cout << ' ' << dut.cycles() - start << '\n';
        } catch (const std::exception& error) {
            throw std::runtime_error("native macroblock " + std::to_string(sample.x) + ": " + error.what());
        }
    }
    check(input.eof(), "unexpected trailing inter vectors");
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
"""
    path.write_text(source)
