"""Extend the sealed AU2 test driver to observe two intra transitions in one VCL."""

from stage_au2_prefix import change


def stage(source, case, predictor, work):
    text = source.read_text()
    end = text.index("int main(int argc, char** argv) try {")
    text = text[:end] + r'''int main(int argc, char** argv) try {
    check(argc == 7, "expected AU0 I420, stall schedule, last address, native inter vectors, and two intra vectors");
    const auto reference = frames(argv[1]);
    const unsigned gap = std::stoul(argv[2]);
    const unsigned last = std::stoul(argv[3]);
    std::ifstream input(argv[4]);
    check(bool(input), "could not open the private native vectors");
    const std::array<IntraCase, 2> intra{read_intra(argv[5]), read_intra(argv[6])};
    Predictor dut;
    NativeCase sample;
    unsigned address = 0;
    unsigned next_intra = 0;
    while (read_case(input, sample)) {
        try {
            const bool reentry = next_intra < intra.size() && address == intra[next_intra].address;
            if (reentry) {
                const auto& test = intra[next_intra++];
                check(sample.x == address + 1, "original inter vector did not follow the intra macroblock");
                dut.report_prefix("INTER_PREFIX", address);
                dut.load_intra_weights(test);
                dut.finish_intra(test, gap);
                dut.verify_committed_edges(test);
                ++address;
                dut.report_prefix("INTRA_PREFIX", address);
            }
            check(sample.x == address && address <= last, "native bounded VCL address differs");
            const auto prior_edges = dut.intra_publication_matches();
            const auto result = dut.predict(reference, sample, gap);
            std::cout << sample.au << ' ' << sample.x << ' ' << sample.expected.size() << ' ' << sample.mvd_updates.size();
            for (unsigned value : result) std::cout << ' ' << value;
            std::cout << '\n';
            if (reentry) {
                const auto edges = dut.intra_publication_matches() - prior_edges;
                check(edges == 32, "the inter successor did not read the committed west edge");
                std::cout << "REENTRY " << address << ' ' << edges << '\n';
                dut.report_prefix("LIVE_INTER", address + 1);
            }
            ++address;
        } catch (const std::exception& error) {
            throw std::runtime_error("native AU2 MB " + std::to_string(address) + ": " + error.what());
        }
    }
    check(input.eof() && address == last + 1 && next_intra == intra.size(), "native AU2 reentry replay count differs");
    dut.report_prefix("WINDOW_END", address);
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
'''
    driver = work / source.name
    driver.write_text(text)
    cases = change(case.read_text(), "    uint64_t modes;\n", "    uint64_t modes;\n    unsigned left_modes, top_modes, left_chroma, top_chroma;\n")
    cases = change(cases, "    test.modes = std::stoull(modes, nullptr, 16);\n",
                   "    test.modes = std::stoull(modes, nullptr, 16);\n"
                   "    input >> test.left_modes >> test.top_modes >> test.left_chroma >> test.top_chroma;\n")
    (work / case.name).write_text(cases)
    prediction = change(predictor.read_text(), """                check(!saw_chroma_context && dut.intra_chroma_context == 64 &&
                      dut.intra_left_modes == 0x2222 && dut.intra_top_modes == 0x2222 &&
                      !dut.intra_left_chroma_nonzero && !dut.intra_top_chroma_nonzero,
                      "B intra mode history or chroma CABAC context differs");
                saw_chroma_context = true;""", r'''                check(!saw_chroma_context && dut.intra_chroma_context == 64 + test.left_chroma + test.top_chroma &&
                      dut.intra_left_modes == test.left_modes && dut.intra_top_modes == test.top_modes &&
                      dut.intra_left_chroma_nonzero == test.left_chroma && dut.intra_top_chroma_nonzero == test.top_chroma,
                      "B intra mode history or chroma CABAC context differs");
                if (test.top_chroma)
                    std::cout << "PRIOR_INTRA_CONTEXT " << test.address << ' ' << dut.intra_chroma_context << ' '
                              << dut.intra_top_modes << ' ' << unsigned(dut.intra_top_chroma_nonzero) << '\n';
                saw_chroma_context = true;''')
    (work / predictor.name).write_text(prediction)
    return driver
