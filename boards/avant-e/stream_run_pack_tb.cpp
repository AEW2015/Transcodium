// SPDX-License-Identifier: 0BSD
#include "Vstream_run_pack.h"

#include <algorithm>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <vector>

using Bytes = std::vector<uint8_t>;

static Bytes load(const char* file) {
    std::ifstream input(file, std::ios::binary);
    if (!input) throw std::runtime_error("cannot read AVC fixture");
    return {std::istreambuf_iterator<char>(input), {}};
}

static Bytes round_trip(Vstream_run_pack& dut, const Bytes& source) {
    Bytes packed;
    size_t at = 0;
    bool pending = false, held = false, held_last = false, done = false;
    uint8_t held_data = 0;
    for (size_t cycle = 0; cycle < 8 * source.size() + 100 && !done; ++cycle) {
        dut.clk = 0;
        dut.in_valid = at < source.size() && (pending || cycle % 11 != 2);
        dut.in_data = at < source.size() ? source[at] : 0;
        dut.in_last = dut.in_valid && at + 1 == source.size();
        dut.out_ready = cycle % 13 != 2 && cycle % 129 >= 9;
        dut.eval();
        if (held && (!dut.out_valid || dut.out_data != held_data || bool(dut.out_last) != held_last))
            throw std::runtime_error("packing output changed while stalled");
        held = dut.out_valid && !dut.out_ready;
        held_data = dut.out_data;
        held_last = dut.out_last;
        pending = dut.in_valid && !dut.in_ready;
        if (dut.in_valid && dut.in_ready) ++at;
        if (dut.out_valid && dut.out_ready) {
            packed.push_back(dut.out_data);
            done = dut.out_last;
        }
        dut.clk = 1;
        dut.eval();
    }
    if (!done || at != source.size()) throw std::runtime_error("packing timed out");
    Bytes decoded;
    for (size_t i = 0; i < packed.size(); ++i) {
        if (packed[i] == 255) {
            if (i + 2 >= packed.size() || !packed[i + 1])
                throw std::runtime_error("invalid run marker");
            decoded.insert(decoded.end(), packed[i + 1], packed[i + 2]);
            i += 2;
        } else decoded.push_back(packed[i]);
    }
    if (decoded != source) throw std::runtime_error("packing was not lossless");
    return packed;
}

int main(int argc, char** argv) try {
    if (argc != 3) throw std::runtime_error("expected an AVC input picture and packed output path");
    Vstream_run_pack dut;
    dut.reset = 1;
    dut.clk = 0;
    dut.eval();
    dut.clk = 1;
    dut.eval();
    dut.reset = 0;
    Bytes edge{1, 2, 3, 3, 0, 0, 0, 255};
    edge.insert(edge.end(), 513, 128);
    edge.insert(edge.end(), {255, 255, 0, 0, 0, 0, 1, 1});
    round_trip(dut, edge);
    round_trip(dut, {255});
    const Bytes raw = load(argv[1]);
    const auto packed = round_trip(dut, raw);
    std::ofstream output(argv[2], std::ios::binary);
    output.write(reinterpret_cast<const char*>(packed.data()), packed.size());
    if (!output) throw std::runtime_error("cannot write packed capture");
    std::cout << "STREAM_RUN_PACK_PASS input_bytes=" << raw.size()
              << " packed_bytes=" << packed.size() << '\n';
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
