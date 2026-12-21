"""Publish the first-row spatial Direct A neighbor from the original right edge."""

from stage_au2_prefix import change


def entropy(text):
    return change(text, """                left_mv_x <= coded_mv_x;
                left_mv_y <= coded_mv_y;""", """                // A for the next first-row 16x16 prediction is the top-right motion cell.
                left_mv_x <= coded_split_8x16 ? coded_second_mv_x : coded_mv_x;
                left_mv_y <= coded_split_8x16 ? coded_second_mv_y : coded_mv_y;""")


def driver(text):
    text = change(text, """        // The second macroblock must use its retained neighbor's surface even
        // when the live slice-reference input is driven to a different handle.
        check((sample.x == 0 && sample.direction == 1) || (sample.x == 1 && sample.direction == 4),
              "expected the original coded L0 and spatial-Direct prefix");
        const unsigned handle = handles[0];
        dut.slice_l0_handle = sample.x == 1 ? handles[0] ^ 0xffff : handles[0];
""", """        // A first-row Direct block must retain its neighbor's surface despite a different live input.
        check(sample.x < 240 && (sample.direction == 1 || sample.direction == 4),
              "expected original first-row L0 or spatial Direct");
        const unsigned handle = handles[0];
        dut.slice_l0_handle = sample.direction == 4 ? handles[0] ^ 0xffff : handles[0];
""")
    text = change(text, """        check(dut.native_first_row_direct == (sample.x == 1), "native AU4 selected the wrong Direct path");""",
                  """        check(dut.native_first_row_direct == (sample.direction == 4), "native AU4 selected the wrong Direct path");""")
    text = change(text, "    void tick() {\n", "    uint64_t model_cycles = 0;\n\n    void tick() {\n        ++model_cycles;\n")
    text = change(text, "    unsigned reference_handle() const { return dut.motion_reference; }",
                  "    unsigned reference_handle() const { return dut.motion_reference; }\n"
                  "    uint64_t cycles() const { return model_cycles; }")
    entry = text.index("int main(int argc, char** argv) try {")
    return text[:entry] + r'''int main(int argc, char** argv) try {
    check(argc == 7, "expected AU0/AU3 I420, stall schedule, AU4 vectors, AU3 co-located records and prefix length");
    const std::array<std::vector<uint8_t>, 2> refs{frames(argv[1]), frames(argv[2])};
    const unsigned gap = std::stoul(argv[3]), count = std::stoul(argv[6]);
    check(count > 2 && count <= 240, "expected a bounded prefix of the original first row");
    std::ifstream input(argv[4]), colocated(argv[5]);
    Predictor dut(count - 1, false);
    NativeCase sample;
    for (unsigned address = 0; address < count; ++address) {
        unsigned record, active, intra, long_term, whole, ref0;
        uint64_t x, y;
        check(bool(colocated >> record >> active >> intra >> long_term >> whole >> ref0 >> x >> y) && record == address,
              "missing the native AU3 co-located record");
        check(read_case(input, sample) && sample.x == address, "missing original AU4 CABAC vectors");
        check(active == (sample.direction == 4), "source record is detached from its inferred motion");
        dut.colocated(active, intra, long_term, whole, ref0, x, y);
        try {
            const auto start = dut.cycles();
            const auto result = dut.predict(refs, sample, gap);
            const char* tag = !address ? "MB0" : address == 1 ? "LIVE_DIRECT" : "FIRST_ROW_MB";
            std::cout << tag << ' ' << sample.au << ' ' << dut.reference_handle() << ' '
                      << sample.expected.size() << ' ' << sample.blocks.size() << ' ' << sample.mvd_updates.size();
            for (const auto value : result) std::cout << ' ' << value;
            if (address >= 2) std::cout << ' ' << dut.cycles() - start;
            std::cout << '\n';
            dut.report_prefix(!address ? "MB0_END" : address == 1 ? "DIRECT_END" : "FIRST_ROW_END", address + 1);
        } catch (const std::exception& error) {
            throw std::runtime_error("native AU4 MB " + std::to_string(address) + ": " + error.what());
        }
    }
    unsigned unexpected;
    check(!(input >> unexpected) && input.eof() && !(colocated >> unexpected) && colocated.eof(),
          "unexpected trailing original first-row records");
    std::cout << "FIRST_ROW_TOTAL " << count << ' ' << dut.cycles() << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
'''
