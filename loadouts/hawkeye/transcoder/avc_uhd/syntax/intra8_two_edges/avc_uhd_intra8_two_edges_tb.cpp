#include "Vavc_uhd_intra8_two_edges.h"

#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
void check(bool pass, const std::string& message) {
    if (!pass) throw std::runtime_error(message);
}

template <std::size_t Words>
void read_wide(const std::string& hex, VlWide<Words>& words) {
    check(hex.size() == Words * 8, "invalid packed test-vector width");
    for (std::size_t word = 0; word < Words; ++word)
        words[word] = std::stoul(hex.substr(hex.size() - 8 * (word + 1), 8), nullptr, 16);
}

struct Block {
    VlWide<32> residual;
    VlWide<16> expected;
};

struct Source {
    unsigned mb_address, qp, modes, corner;
    uint64_t above_right;
    VlWide<4> above, west;
    VlWide<16> weights;
    std::array<Block, 4> blocks;
};

bool read(std::istream& input, Source& vector) {
    if (!(input >> vector.mb_address)) return false;
    std::string weights, above, above_right, west, residual, expected;
    input >> vector.qp >> vector.modes >> vector.corner >> weights >> above >> above_right >> west;
    check(bool(input), "incomplete original I8 macroblock vector");
    read_wide(weights, vector.weights);
    read_wide(above, vector.above);
    read_wide(west, vector.west);
    vector.above_right = std::stoull(above_right, nullptr, 16);
    for (Block& block : vector.blocks) {
        input >> residual >> expected;
        check(bool(input), "incomplete original I8 block vector");
        read_wide(residual, block.residual);
        read_wide(expected, block.expected);
    }
    return true;
}

class Replay {
    Vavc_uhd_intra8_two_edges dut;

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

public:
    Replay() {
        dut.clk = 0;
        dut.reset = 1;
        dut.start_valid = dut.residual_valid = dut.residual_error = dut.out_ready = 0;
        dut.eval();
        tick();
        dut.reset = 0;
        dut.eval();
    }

    void run(const Source& vector, unsigned gaps) {
        check(dut.start_ready, "reconstruction busy at a new macroblock");
        dut.qp = vector.qp;
        dut.modes = vector.modes;
        dut.weights = vector.weights;
        dut.external_above_available = 1;
        dut.external_above_right_available = 1;
        dut.external_above_left_available = 1;
        dut.external_left_available = 1;
        dut.external_above = vector.above;
        dut.external_above_right = vector.above_right;
        dut.external_above_left = vector.corner;
        dut.external_left = vector.west;
        dut.start_valid = 1;
        dut.eval();
        tick();
        dut.start_valid = 0;
        unsigned offered = 0, retired = 0, cycle = 0;
        bool holding = false;
        while (retired != vector.blocks.size()) {
            check(cycle < 5000, "I8 reconstruction timed out");
            if (!holding && offered < vector.blocks.size() && cycle % (gaps + 1) == 0) {
                dut.residual_levels = vector.blocks[offered].residual;
                holding = true;
            }
            dut.residual_valid = holding;
            dut.out_ready = cycle % (gaps + 1) == gaps;
            dut.eval();
            if (holding && dut.residual_ready) {
                holding = false;
                ++offered;
            }
            if (dut.out_valid) {
                check(!dut.out_error && dut.out_index == retired && dut.out_last == (retired == 3),
                      "incorrect output ordering or prediction error");
                const Block& expected = vector.blocks[retired];
                if (dut.pixels != expected.expected) {
                    for (unsigned pos = 0; pos < 64; ++pos) {
                        const unsigned shift = 8 * (pos % 4);
                        const unsigned observed = (dut.pixels[pos / 4] >> shift) & 255;
                        const unsigned reference = (expected.expected[pos / 4] >> shift) & 255;
                        check(observed == reference, "block " + std::to_string(retired) + " pixel " +
                              std::to_string(pos) + " stock " + std::to_string(reference) +
                              " RTL " + std::to_string(observed));
                    }
                }
                if (dut.out_ready) ++retired;
            }
            tick();
            ++cycle;
        }
        check(offered == vector.blocks.size(), "a residual block was not consumed");
    }
};
}

int main(int argc, char** argv) try {
    check(argc == 3, "expected test vectors and stall count");
    std::ifstream input(argv[1]);
    check(bool(input), "could not open private I8 vectors");
    const unsigned gaps = std::stoul(argv[2]);
    Replay replay;
    Source vector;
    unsigned count = 0;
    while (read(input, vector)) {
        try {
            replay.run(vector, gaps);
        } catch (const std::exception& error) {
            throw std::runtime_error("original macroblock " + std::to_string(vector.mb_address) + ": " + error.what());
        }
        ++count;
    }
    check(input.eof(), "invalid trailing data");
    std::cout << count << ' ' << count * 4 << ' ' << count * 256 << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
