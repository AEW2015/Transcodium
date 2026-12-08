"""Reuse the sealed native motion fetch checks with an original CABAC start."""

from stage_mvd_replay import change


DRIVER = r"""
struct NativeCase {
    unsigned au, raw_type, qp, initial, mb_type, direction, type_bits, type_range, type_offset;
    unsigned mvd_bits, mvd_range, mvd_offset;
    int mv_x, mv_y;
    uint64_t payload;
    std::vector<std::array<unsigned, 3>> mvd_updates;
    std::array<uint8_t, 384> expected;
};

bool read_case(std::istream& input, NativeCase& test_case) {
    if (!(input >> test_case.au)) return false;
    std::string payload, hex;
    unsigned commits;
    input >> test_case.raw_type >> test_case.qp >> test_case.initial >> test_case.mb_type >> test_case.direction
          >> test_case.type_bits >> test_case.type_range >> test_case.type_offset >> test_case.mvd_bits
          >> test_case.mvd_range >> test_case.mvd_offset >> test_case.mv_x >> test_case.mv_y >> payload >> hex >> commits;
    check(bool(input) && hex.size() == 2 * test_case.expected.size(), "invalid native CABAC/prediction vector");
    test_case.payload = std::stoull(payload, nullptr, 16);
    for (unsigned i = 0; i < test_case.expected.size(); ++i)
        test_case.expected[i] = (nibble(hex[2 * i]) << 4) | nibble(hex[2 * i + 1]);
    test_case.mvd_updates.resize(commits);
    for (auto& state : test_case.mvd_updates) {
        input >> state[0] >> state[1] >> state[2];
        check(bool(input), "incomplete MVD context update reference");
    }
    return true;
}

"""

START = r"""    void start(const NativeCase& sample, unsigned gap) {
        dut.reset = 1;
        dut.event_valid = dut.slice_finish = dut.mb_valid = dut.update_ready = 0;
        dut.result_ready = dut.accept_mvd = 0;
        dut.fetch_ready = dut.fetch_response_valid = dut.fetch_response_error = dut.out_ready = 0;
        dut.eval();
        tick();
        dut.reset = 0;
        dut.eval();
        check(dut.event_ready, "CABAC feeder not ready");
        dut.payload = sample.payload;
        dut.mb_slice_type = sample.raw_type;
        dut.slice_qpy = sample.qp;
        dut.event_valid = 1;
        tick();
        dut.event_valid = 0;
        for (unsigned cycle = 0; !dut.start_done && cycle < 100; ++cycle) tick();
        check(dut.start_done && !dut.start_error && !dut.slice_error && dut.cod_range == 510 &&
              dut.cod_offset == sample.initial && dut.bits_read == 9, "original CABAC initial state differs");
        check(dut.mb_ready, "first native MB not ready");
        dut.mb_valid = 1;
        tick();
        dut.mb_valid = 0;
        for (unsigned cycle = 0; !dut.result_valid && cycle < 400; ++cycle) {
            dut.update_ready = cycle % (gap + 1) == gap;
            tick();
        }
        check(dut.result_valid && !dut.result_error && dut.result_mb_type == sample.mb_type &&
              dut.result_part_mode0 == sample.direction && dut.skip_done && !dut.skip_error && !dut.slice_error,
              "native P/B type differs");
        check(dut.bits_read == sample.type_bits && dut.cod_range == sample.type_range &&
              dut.cod_offset == sample.type_offset && dut.context_updates == 4, "sealed post-type state differs");
        dut.result_ready = 1;
        tick();
        dut.result_ready = 0;
        unsigned commit = 0;
        for (unsigned cycle = 0; !dut.mvd_valid && cycle < 2000; ++cycle) {
            dut.update_ready = cycle % (gap + 1) == gap;
            dut.eval();
            if (dut.mvd_context_commit) {
                check(commit < sample.mvd_updates.size(), "unexpected MVD context update");
                const auto& state = sample.mvd_updates[commit++];
                check(dut.mvd_update_index == state[0] && dut.mvd_update_state == state[1] &&
                      dut.mvd_update_mps == state[2], "MVD context bank or update order differs");
            }
            tick();
        }
        check(dut.mvd_valid && !dut.mvd_error && int16_t(dut.mvd_x) == sample.mv_x && int16_t(dut.mvd_y) == sample.mv_y,
              "original signed MVD differs");
        check(dut.bits_read == sample.mvd_bits && dut.cod_range == sample.mvd_range &&
              dut.cod_offset == sample.mvd_offset && commit == sample.mvd_updates.size() &&
              dut.context_updates == sample.mvd_updates.size() + 4 && !dut.slice_error,
              "MVD terminal arithmetic/context differs");
        for (unsigned stall = 0; stall < gap; ++stall) {
            tick();
            check(dut.mvd_valid && !dut.mvd_error && int16_t(dut.mvd_x) == sample.mv_x &&
                  int16_t(dut.mvd_y) == sample.mv_y && dut.bits_read == sample.mvd_bits,
                  "MVD output changed under backpressure");
        }

        // In this single-reference slice-start case the derived predictor is
        // zero. The RTL wire, not the oracle vector, starts motion prediction.
        dut.accept_mvd = 1;
        tick();
        dut.accept_mvd = 0;
        dut.slice_finish = 1;
        tick();
        check(dut.slice_complete && !dut.slice_error, "bounded original CABAC window did not drain");
        dut.slice_finish = 0;
    }
"""

MAIN = r"""
int main(int argc, char** argv) try {
    check(argc == 4, "expected native I420 reference, CABAC/motion vectors, and stall count");
    const auto reference = frames(argv[1]);
    std::ifstream input(argv[2]);
    check(bool(input), "could not open private native source vectors");
    const unsigned gap = std::stoul(argv[3]);
    Predictor dut;
    NativeCase sample;
    while (read_case(input, sample)) {
        try {
            const auto [reads, clamps] = dut.predict(reference, sample, gap);
            std::cout << sample.au << ' ' << sample.expected.size() << ' ' << sample.mvd_updates.size() << ' '
                      << reads << ' ' << clamps << '\n';
        } catch (const std::exception& error) {
            throw std::runtime_error("native AU " + std::to_string(sample.au) + ": " + error.what());
        }
    }
    check(input.eof(), "unexpected trailing native CABAC data");
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
"""


def stage(path, work):
    source = path.read_text().replace("Vavc_uhd_inter_first_predict", "Vsony_first_mvd_motion_tb", 2)
    first, last = source.index("bool read_case("), source.index("int floor_div(")
    source = source[:first] + DRIVER + source[last:]
    first = source.index("    void start(")
    last = source.index("\npublic:", first)
    source = source[:first] + START + source[last:]
    source = change(source, """    std::array<unsigned, 2> predict(const std::vector<uint8_t>& reference, int mv_x, int mv_y,
                                    const std::array<uint8_t, 384>& expected, unsigned gap) {
        start(mv_x, mv_y);""",
                    """    std::array<unsigned, 2> predict(const std::vector<uint8_t>& reference,
                                    const NativeCase& sample, unsigned gap) {
        start(sample, gap);
        const auto& expected = sample.expected;
        const int mv_x = sample.mv_x, mv_y = sample.mv_y;""")
    source = change(source, "        dut.start_valid = dut.fetch_ready =", "        dut.event_valid = dut.fetch_ready =")
    first = source.index("    void errors()")
    last = source.index("};\n}", first)
    source = source[:first] + source[last:]
    source = source[:source.index("int main(")] + MAIN
    generated = work / "sony_first_mvd_motion_tb.cpp"
    generated.write_text(source)
    return generated
