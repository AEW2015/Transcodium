"""Integrate the co-located spatial-Direct decision into the retained B motion path."""

from stage_au2_prefix import change


PORTS = """    input  logic first_row_colocated_valid, first_row_colocated_intra, first_row_colocated_long, first_row_colocated_whole,
    input  logic [3:0] first_row_colocated_ref0,
    input  logic [63:0] first_row_colocated_x, first_row_colocated_y,
    output logic native_first_row_direct,
"""


def stage_entropy(source, work):
    text = change(source.read_text(), "    output logic motion_inferred,\n", PORTS + "    output logic motion_inferred,\n")
    marker = "    assign motion_inferred = mvd_valid && inferred_coded;\n"
    text = change(text, marker, """    logic left_ref_valid, left_list, active_list, first_row_supported, first_row_list, first_row_admission, active_first_row;
    logic [15:0] left_reference;
    logic signed [15:0] left_mv_x, left_mv_y, first_row_mv_x, first_row_mv_y;
    avc_uhd_b_first_row_direct native_spatial_direct (
        .left_list_valid(left_ref_valid ? (left_list ? 2'b10 : 2'b01) : 2'b00), .left_mv_x, .left_mv_y,
        .colocated_intra(first_row_colocated_intra), .colocated_long_term(first_row_colocated_long),
        .colocated_partition_16x16(first_row_colocated_whole), .colocated_l0_is_ref0(first_row_colocated_ref0),
        .colocated_mv_x(first_row_colocated_x), .colocated_mv_y(first_row_colocated_y),
        .supported(first_row_supported), .result_list(first_row_list), .result_mv_x(first_row_mv_x), .result_mv_y(first_row_mv_y)
    );
    assign first_row_admission = inferred_start && first_row_colocated_valid && !slice_top_available && macroblock_x != 0 &&
                                 spatial_direct && direct_8x8_inference && unweighted && first_row_supported &&
                                 (first_row_list ? single_active_l1 : single_active_l0);
    assign native_first_row_direct = mvd_valid && inferred_coded && active_first_row;
""" + marker)
    text = change(text, """    assign mvd_error = coded_mvd_error || (mvd_valid && (!reference_valid ||
                       (motion_inferred && !(spatial_direct && direct_8x8_inference && unweighted &&
                                             single_active_l1 && colocated_intra))));""",
                  """    assign mvd_error = coded_mvd_error || (mvd_valid && (!reference_valid ||
                       (motion_inferred && !(active_first_row || (spatial_direct && direct_8x8_inference && unweighted &&
                                             single_active_l1 && colocated_intra)))));""")
    text = change(text, """    // A slice owns one L1 reference. Coded admission captures its handle;
    // inferred motion never samples the live per-macroblock handle.""",
                  "    // Capture coded reference selection and publish the left motion on macroblock retirement.")
    text = change(text, "            {current_skipped, left_direct, top_direct, reference_valid} <= '0;",
                  "            {current_skipped, left_direct, top_direct, reference_valid, left_ref_valid, active_first_row} <= '0;")
    text = change(text, """            if (mvd_start && !inferred_start) begin
                saved_reference <= rectangular_start && coded_uses_l0 ? slice_l0_handle : slice_l1_handle;
                reference_valid <= 1;
            end
            if (commit_intra || (end_valid && end_ready && !end_error && !end_of_slice)) begin""",
                  """            if (mvd_start) begin
                active_first_row <= first_row_admission;
                if (!inferred_start) begin
                    active_list <= !(rectangular_start && coded_uses_l0);
                    saved_reference <= rectangular_start && coded_uses_l0 ? slice_l0_handle : slice_l1_handle;
                    reference_valid <= 1;
                end else if (first_row_admission) begin
                    active_list <= first_row_list;
                    saved_reference <= left_reference;
                    reference_valid <= 1;
                end
            end
            if (commit_intra || (end_valid && end_ready && !end_error && !end_of_slice)) begin
                left_ref_valid <= !commit_intra && reference_valid;
                left_list <= active_list;
                left_reference <= saved_reference;
                left_mv_x <= coded_mv_x;
                left_mv_y <= coded_mv_y;""")
    marker = "        .mb_x(macroblock_x), .slice_top_available, .infer_direct_motion(inferred_start),\n"
    text = change(text, marker, marker + "        .direct_override_valid(first_row_admission), .direct_override_x(first_row_mv_x), .direct_override_y(first_row_mv_y),\n")
    output = work / source.name
    output.write_text(text)
    return output


def stage_motion(source, work):
    text = change(source.read_text(), "    input  logic split_8x16, split_16x8, split_8x8, infer_direct_motion,\n",
                  "    input  logic split_8x16, split_16x8, split_8x8, infer_direct_motion,\n"
                  "    input  logic direct_override_valid,\n    input  logic signed [15:0] direct_override_x, direct_override_y,\n")
    marker = "    logic signed [15:0] predictor_x, predictor_y, mvd_x, mvd_y;\n"
    text = change(text, marker, marker + "    logic override_saved;\n    logic signed [15:0] override_mv_x, override_mv_y;\n")
    marker = "                    out_inferred <= infer_direct_motion;\n"
    text = change(text, marker, marker + "                    override_saved <= direct_override_valid;\n"
                  "                    override_mv_x <= direct_override_x;\n                    override_mv_y <= direct_override_y;\n")
    text = change(text, """                    parts[0] <= {2'b11, 8'd0, 8'd0, predictor_x, predictor_y};
                    out_error <= !(a_matches || b_matches || c_available);""",
                  """                    parts[0] <= {2'b11, 8'd0, 8'd0, override_saved ? override_mv_x : predictor_x,
                                                       override_saved ? override_mv_y : predictor_y};
                    out_error <= !(override_saved || a_matches || b_matches || c_available);""")
    output = work / source.name
    output.write_text(text)
    return output


def stage_top(source, work):
    text = change(source.read_text(), "    output logic motion_inferred,\n", PORTS + "    output logic motion_inferred,\n")
    marker = "        .single_active_l1, .colocated_intra, .motion_inferred, .motion_reference,\n"
    text = change(text, marker, marker + "        .first_row_colocated_valid, .first_row_colocated_intra, .first_row_colocated_long, .first_row_colocated_whole,\n"
                  "        .first_row_colocated_ref0, .first_row_colocated_x, .first_row_colocated_y, .native_first_row_direct,\n")
    output = work / source.name
    output.write_text(text)
    return output


def stage_driver(source, work):
    text = source.read_text()
    text = change(text, """        check(sample.direction == 1 || sample.direction == 2, "coded AU4/AU5 MB0 list is unavailable");
        const unsigned handle = handles[sample.direction - 1];
        dut.slice_l0_handle = handles[0];""",
                  """        check((sample.x == 0 && sample.direction == 1) || (sample.x == 1 && sample.direction == 4),
              "expected the original coded L0 and spatial-Direct prefix");
        const unsigned handle = handles[0];
        dut.slice_l0_handle = sample.x == 1 ? handles[0] ^ 0xffff : handles[0];""")
    text = change(text, "        const unsigned handle = handles[sample.direction - 1];", "        const unsigned handle = handles[0];")
    marker = "        check(matches_partitions(), \"second partition motion or split direction differs\");\n"
    text = change(text, marker, marker + "        check(dut.native_first_row_direct == (sample.x == 1), \"native AU4 selected the wrong Direct path\");\n")
    marker = "    unsigned reference_handle() const { return dut.motion_reference; }\n"
    text = change(text, marker, marker + """
    void colocated(bool active, bool intra, bool long_term, bool whole, unsigned ref0, uint64_t x, uint64_t y) {
        dut.first_row_colocated_valid = active;
        dut.first_row_colocated_intra = intra;
        dut.first_row_colocated_long = long_term;
        dut.first_row_colocated_whole = whole;
        dut.first_row_colocated_ref0 = ref0;
        dut.first_row_colocated_x = x;
        dut.first_row_colocated_y = y;
    }
""")
    entry = text.index("int main(int argc, char** argv) try {")
    text = text[:entry] + r'''int main(int argc, char** argv) try {
    check(argc == 6, "expected AU0/AU3 I420, stall schedule, live AU4 vectors, and AU3 co-located motion");
    const std::array<std::vector<uint8_t>, 2> refs{frames(argv[1]), frames(argv[2])};
    const unsigned gap = std::stoul(argv[3]);
    std::ifstream input(argv[4]), colocated(argv[5]);
    unsigned intra, long_term, whole, ref0;
    uint64_t x, y;
    check(bool(colocated >> intra >> long_term >> whole >> ref0 >> x >> y), "missing pinned AU3 P co-located motion");
    Predictor dut(1, false);
    NativeCase sample;
    for (unsigned address = 0; address < 2; ++address) {
        check(read_case(input, sample) && sample.x == address, "expected the original AU4 MB0 and MB1 records");
        dut.colocated(address == 1, intra, long_term, whole, ref0, x, y);
        try {
            const auto result = dut.predict(refs, sample, gap);
            std::cout << (address ? "LIVE_DIRECT " : "MB0 ") << sample.au << ' ' << dut.reference_handle() << ' '
                      << sample.expected.size() << ' ' << sample.blocks.size() << ' ' << sample.mvd_updates.size();
            for (const auto value : result) std::cout << ' ' << value;
            std::cout << '\n';
            dut.report_prefix(address ? "DIRECT_END" : "MB0_END", address + 1);
        } catch (const std::exception& error) {
            throw std::runtime_error("native AU4 MB " + std::to_string(address) + ": " + error.what());
        }
    }
    unsigned unexpected;
    check(!(input >> unexpected) && input.eof(), "unexpected trailing native AU4 records");
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
'''
    output = work / source.name
    output.write_text(text)
    return output
