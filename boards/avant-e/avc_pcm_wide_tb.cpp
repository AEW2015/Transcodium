// SPDX-License-Identifier: 0BSD
#include "Vavc_pcm_encode_wide.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <vector>

static std::vector<uint8_t> load(const char* path) {
    std::ifstream file(path, std::ios::binary);
    if (!file) throw std::runtime_error("cannot open fixture");
    return {std::istreambuf_iterator<char>(file), {}};
}

int main(int argc, char** argv) try {
    if (argc < 3 || argc % 2 != 1) throw std::runtime_error("expected PCM and AVC packet pairs");
    Vavc_pcm_encode_wide dut;
    dut.clk = 0;
    dut.reset = 1;
    dut.eval();
    dut.clk = 1;
    dut.eval();
    dut.reset = 0;
    constexpr size_t frame = 120 * 68 * 384;
    size_t escapes = 0;
    for (int arg = 1; arg < argc; arg += 2) {
        const auto samples = load(argv[arg]);
        const auto expected = load(argv[arg + 1]);
        if (samples.size() != frame || expected.empty()) throw std::runtime_error("wrong fixture extent");
        size_t accepted = 0, emitted = 0;
        bool finished = false;
        for (size_t cycle = 0; cycle < 2*frame && !finished; ++cycle) {
            dut.clk = 0;
            dut.in_valid = accepted < samples.size();
            dut.in_data = 0;
            if (dut.in_valid) {
                for (unsigned n=0; n<4; ++n) dut.in_data |= uint32_t(samples[accepted+n]) << (8*n);
            }
            dut.out_ready = cycle % 7 != 2;
            dut.eval();
            if (dut.in_valid && dut.in_ready) accepted += 4;
            if (dut.out_valid && dut.out_ready) {
                if (!(dut.out_count == 1 || dut.out_count == 2))
                    throw std::runtime_error("bad output byte count");
                for (unsigned n=0; n<dut.out_count; ++n) {
                    const auto value = uint8_t(dut.out_data >> (8*n));
                    if (emitted >= expected.size() || value != expected[emitted])
                        throw std::runtime_error("wide AVC byte mismatch at " + std::to_string(emitted));
                    if (emitted >= 2 && value == 3 && expected[emitted-1] == 0 && expected[emitted-2] == 0)
                        ++escapes;
                    ++emitted;
                }
                finished = dut.out_last;
                if (finished != (emitted == expected.size()))
                    throw std::runtime_error("invalid packet boundary");
            }
            dut.clk = 1;
            dut.eval();
        }
        if (!finished || accepted != frame) throw std::runtime_error("incomplete AVC packet");
    }
    if (!escapes) throw std::runtime_error("fixture did not exercise emulation prevention");
    std::cout << "AVC_PCM_WIDE_PASS escape_triplets=" << escapes << '\n';
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
