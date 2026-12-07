// SPDX-License-Identifier: 0BSD
#include "Vavc_hevc_pcm.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using Bytes = std::vector<uint8_t>;

Bytes read_file(const char* path) {
    std::ifstream file(path, std::ios::binary);
    if (!file) throw std::runtime_error(std::string("cannot open ") + path);
    return {std::istreambuf_iterator<char>(file), {}};
}

void reset(Vavc_hevc_pcm& dut) {
    dut.reset = 1;
    dut.in_valid = 0;
    dut.out_ready = 0;
    dut.clk = 0;
    dut.eval();
    dut.clk = 1;
    dut.eval();
    dut.reset = 0;
}

uint64_t replay(Vavc_hevc_pcm& dut, const Bytes& input, const Bytes& expected, std::ostream& output) {
    if (input.empty()) throw std::runtime_error("empty AVC fixture");
    const bool expect_rejection = expected.empty();
    size_t sent = 0, received = 0;
    bool offered = false, held = false;
    uint8_t held_data = 0;
    bool held_last = false;
    for (uint64_t cycle = 0; cycle < input.size() * 4 + 1000; ++cycle) {
        dut.clk = 0;
        dut.in_valid = sent < input.size() && (offered || cycle % 19 != 4);
        dut.in_data = sent < input.size() ? input[sent] : 0;
        dut.in_last = dut.in_valid && sent + 1 == input.size();
        dut.out_ready = cycle % 11 != 3 && cycle % 127 >= 8;
        dut.eval();

        if (dut.error) {
            if (expect_rejection && sent == input.size() && !dut.out_valid && !dut.out_last)
                return cycle;
            throw std::runtime_error("unexpected AVC decode error");
        }
        if (held && (!dut.out_valid || dut.out_data != held_data || bool(dut.out_last) != held_last))
            throw std::runtime_error("HEVC output changed under backpressure");
        held = dut.out_valid && !dut.out_ready;
        held_data = dut.out_data;
        held_last = dut.out_last;
        offered = dut.in_valid && !dut.in_ready;
        if (dut.in_valid && dut.in_ready) ++sent;

        const bool completed = dut.out_valid && dut.out_ready && dut.out_last;
        if (dut.out_valid && dut.out_ready && !expect_rejection) {
            if (received >= expected.size() || expected[received] != dut.out_data)
                throw std::runtime_error("HEVC byte mismatch at " + std::to_string(received));
            output.put(char(dut.out_data));
            ++received;
            if (bool(dut.out_last) != (received == expected.size()))
                throw std::runtime_error("invalid HEVC access-unit boundary");
        }
        dut.clk = 1;
        dut.eval();
        if (completed) {
            if (expect_rejection || sent != input.size())
                throw std::runtime_error("HEVC frame completed before a valid AVC tail");
            return cycle + 1;
        }
    }
    throw std::runtime_error("joined replay timed out");
}
}

int main(int argc, char** argv) try {
    if (argc < 4)
        throw std::runtime_error("usage: avc_hevc_tb expected.hevc capture.hevc picture.h264 [...]");
    const auto reference = read_file(argv[1]);
    std::ofstream output(argv[2], std::ios::binary);
    if (!output) throw std::runtime_error("cannot open HEVC capture");
    constexpr std::array<uint8_t, 6> vps = {0, 0, 0, 1, 0x40, 1};

    Vavc_hevc_pcm dut;
    auto bad = read_file(argv[3]);
    if (bad.size() < 2048) throw std::runtime_error("short first AVC fixture");
    reset(dut);
    replay(dut, Bytes(bad.begin(), bad.begin() + bad.size() / 2), {}, output);
    reset(dut);
    bad.back() ^= 1;
    replay(dut, bad, {}, output);
    reset(dut);

    auto start = reference.begin();
    uint64_t total_cycles = 0;
    for (int arg = 3; arg < argc; ++arg) {
        if (reference.end() - start < static_cast<ptrdiff_t>(vps.size()) ||
            !std::equal(vps.begin(), vps.end(), start))
            throw std::runtime_error("missing expected VPS");
        const auto next = std::search(start + vps.size(), reference.end(), vps.begin(), vps.end());
        const Bytes expected(start, next);
        const auto cycles = replay(dut, read_file(argv[arg]), expected, output);
        std::cout << "picture=" << arg - 2 << " hevc_bytes=" << expected.size()
                  << " cycles=" << cycles << '\n';
        total_cycles += cycles;
        start = next;
    }
    if (start != reference.end() || !output) throw std::runtime_error("incomplete joined replay");
    dut.final();
    std::cout << "JOINED_AVC_HEVC_PASS pictures=" << argc - 3 << " bytes=" << reference.size()
              << " cycles=" << total_cycles << " malformed_pictures_recovered=2\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
