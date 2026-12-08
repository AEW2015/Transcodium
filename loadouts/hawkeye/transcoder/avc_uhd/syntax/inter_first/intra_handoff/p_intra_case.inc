struct IntraCase {
    unsigned address, luma_pattern, chroma_pattern, chroma_mode, qp;
    int delta;
    uint64_t modes;
    std::array<unsigned, 7> skip{};
    std::array<unsigned, 3> previous{}, type{}, transform{}, post_modes{}, header{}, residual{}, end{};
    std::array<NativeCase::Block, 14> blocks{};
    std::array<uint8_t, 75> edges{};
    std::array<uint8_t, 64> weights{};
    std::array<uint8_t, 384> pixels{};
};

IntraCase read_intra(const char* filename) {
    std::ifstream input(filename);
    IntraCase test{};
    std::string modes;
    input >> test.address >> test.luma_pattern >> test.chroma_pattern >> test.chroma_mode >> test.qp >> test.delta >> modes;
    check(bool(input), "could not read native intra vectors");
    test.modes = std::stoull(modes, nullptr, 16);
    for (auto& value : test.skip) input >> value;
    for (auto* state : {&test.previous, &test.type, &test.transform, &test.post_modes, &test.header, &test.residual, &test.end})
        for (auto& value : *state) input >> value;
    for (auto& block : test.blocks) {
        input >> block.coded >> block.mask;
        for (auto& level : block.levels) input >> level;
    }
    auto bytes = [&input](auto& result) {
        std::string hex;
        input >> hex;
        check(bool(input) && hex.size() == 2 * result.size(), "invalid native intra byte vector");
        for (unsigned i = 0; i < result.size(); ++i) result[i] = (nibble(hex[2*i]) << 4) | nibble(hex[2*i+1]);
    };
    bytes(test.edges);
    bytes(test.weights);
    bytes(test.pixels);
    check(bool(input), "incomplete native intra test vector");
    return test;
}
