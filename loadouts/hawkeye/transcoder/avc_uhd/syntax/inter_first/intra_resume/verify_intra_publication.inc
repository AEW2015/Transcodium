    void verify_intra_publication(unsigned address) {
        check(intra_replay != nullptr, "embedded intra vectors were never loaded");
        const auto& test = *intra_replay;
        const bool from_left = address == test.address + 1;
        const bool from_above = address == test.address + 240;
        if (!from_left && !from_above) return;

        check(from_left ? dut.west_available : dut.above_available, "reused intra edge unavailable");
        const auto& luma = from_left ? dut.west_luma : dut.above_luma;
        for (unsigned i = 0; i < 16; ++i) {
            const unsigned tile = from_left ? 1 + 2 * (i / 8) : 2 + i / 8;
            const unsigned tile_sample = from_left ? (i % 8) * 8 + 7 : 56 + i % 8;
            check(uint8_t(luma[i/4] >> (8 * (i%4))) == test.pixels[64 * tile + tile_sample],
                  "published intra luma edge differs from current-picture reference");
            ++publication_matches;
        }
        const std::array<uint64_t, 2> chroma = from_left ? std::array<uint64_t, 2>{dut.west_cb, dut.west_cr}
                                                        : std::array<uint64_t, 2>{dut.above_cb, dut.above_cr};
        for (unsigned plane = 0; plane < chroma.size(); ++plane) {
            for (unsigned i = 0; i < 8; ++i) {
                const unsigned tile_sample = from_left ? 8 * i + 7 : 56 + i;
                check(uint8_t(chroma[plane] >> (8 * i)) == test.pixels[64 * (4 + plane) + tile_sample],
                      "published intra chroma edge differs from current-picture reference");
                ++publication_matches;
            }
        }
    }

    unsigned intra_publication_matches() const { return publication_matches; }
