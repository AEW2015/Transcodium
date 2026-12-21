"""Select either native reference for a coded B macroblock at slice start."""

from stage_au2_prefix import change


def stage(sources, work):
    entropy = sources["pb_b_intra_replay_top.sv"]
    top = sources["sony_b_intra_tb.sv"]
    driver = sources["sony_b_intra_tb.cpp"]
    text = entropy.read_text()
    text = change(text, "    input  logic [15:0] slice_l1_handle,", "    input  logic [15:0] slice_l0_handle, slice_l1_handle,")
    text = change(text, "    input  logic spatial_direct, direct_8x8_inference, unweighted, single_active_l1, colocated_intra,",
                  "    input  logic spatial_direct, direct_8x8_inference, unweighted, single_active_l0, single_active_l1, colocated_intra,")
    marker = "    assign rectangular_start = result_valid && type_result_ready && !want_sub && !result_error && !result_intra &&"
    text = change(text, marker, "    logic coded_uses_l0, coded_uses_l1;\n"
                  "    assign coded_uses_l0 = result_part_mode0 == 1 && single_active_l0;\n"
                  "    assign coded_uses_l1 = result_part_mode0 == 2 && single_active_l1;\n" + marker)
    text = change(text, "                       result_part_mode0 == 2 && single_active_l1 && unweighted && mvd_in_ready &&",
                  "                       (coded_uses_l0 || coded_uses_l1) && unweighted && mvd_in_ready &&")
    text = change(text, "(result_parts == 2 && result_part_mode1 == 2 &&", "(result_parts == 2 && result_part_mode1 == result_part_mode0 &&")
    text = change(text, "                saved_reference <= slice_l1_handle;",
                  "                saved_reference <= rectangular_start && coded_uses_l0 ? slice_l0_handle : slice_l1_handle;")
    (work / entropy.name).write_text(text)
    text = top.read_text()
    text = change(text, "    input  logic [15:0] slice_l1_handle,", "    input  logic [15:0] slice_l0_handle, slice_l1_handle,")
    text = change(text, "    input  logic spatial_direct, direct_8x8_inference, unweighted, single_active_l1, colocated_intra,",
                  "    input  logic spatial_direct, direct_8x8_inference, unweighted, single_active_l0, single_active_l1, colocated_intra,")
    text = change(text, "        .slice_l1_handle, .spatial_direct, .direct_8x8_inference, .unweighted,",
                  "        .slice_l0_handle, .slice_l1_handle, .spatial_direct, .direct_8x8_inference, .unweighted, .single_active_l0,")
    (work / top.name).write_text(text)
    text = driver.read_text()
    text = change(text, "constexpr unsigned handle = 0x3124;", "constexpr std::array<unsigned, 2> handles{0x2115, 0x3124};")
    text = change(text, "        dut.slice_l1_handle = sample.direction == 4 ? (handle ^ 0xffff) : handle;",
                  "        check(sample.direction == 1 || sample.direction == 2, \"coded AU4/AU5 MB0 list is unavailable\");\n"
                  "        const unsigned handle = handles[sample.direction - 1];\n"
                  "        dut.slice_l0_handle = handles[0];\n        dut.slice_l1_handle = handles[1];\n        dut.single_active_l0 = 1;")
    text = change(text, "    std::array<unsigned, 7> predict(const std::vector<uint8_t>& reference,",
                  "    std::array<unsigned, 7> predict(const std::array<std::vector<uint8_t>, 2>& references,")
    text = change(text, "        start(sample, gap);\n", "        start(sample, gap);\n        const unsigned handle = handles[sample.direction - 1];\n")
    text = change(text, "                response_sample = reference[offset[plane] + source_y * width[plane] + source_x];",
                  "                const unsigned list = dut.fetch_handle == handles[1];\n"
                  "                response_sample = references[list][offset[plane] + source_y * width[plane] + source_x];")
    marker = '    void report_prefix(const char* label, unsigned next) const {'
    text = change(text, marker, "    unsigned reference_handle() const { return dut.motion_reference; }\n\n" + marker)
    entry = text.index("int main(int argc, char** argv) try {")
    text = text[:entry] + r'''int main(int argc, char** argv) try {
    check(argc == 5, "expected AU0 and AU3 I420, the stall schedule, and one native MB0 vector");
    const std::array<std::vector<uint8_t>, 2> refs{frames(argv[1]), frames(argv[2])};
    const unsigned gap = std::stoul(argv[3]);
    std::ifstream input(argv[4]);
    NativeCase sample;
    check(read_case(input, sample) && sample.x == 0, "expected the original coded MB0 vector");
    Predictor dut(0, false);
    const auto result = dut.predict(refs, sample, gap);
    std::cout << "MB0 " << sample.au << ' ' << dut.reference_handle() << ' ' << sample.expected.size() << ' '
              << sample.blocks.size() << ' ' << sample.mvd_updates.size();
    for (const auto value : result) std::cout << ' ' << value;
    std::cout << '\n';
    dut.report_prefix("MB0_END", 1);
    check(!read_case(input, sample) && input.eof(), "unexpected trailing native input vectors");
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
'''
    path = work / driver.name
    path.write_text(text)
    return work / entropy.name, work / top.name, path
