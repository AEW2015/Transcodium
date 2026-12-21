#include "Voriginal_i8_macroblock_tb.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

namespace {
using Model = Voriginal_i8_macroblock_tb;

void check(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}

void tick(Model& dut) {
    dut.clk = 0;
    dut.eval();
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

template <std::size_t Words>
void read_hex(const std::string& hex, VlWide<Words>& value) {
    check(hex.size() == Words * 8, "invalid wide hex value");
    for (unsigned i = 0; i < Words; ++i)
        value[i] = std::stoul(hex.substr(hex.size() - 8 * (i + 1), 8), nullptr, 16);
}

struct Block {
    unsigned coded, bits, range, offset;
    uint64_t significance;
    VlWide<32> levels;
    VlWide<16> pixels;
};

struct Source {
    unsigned initial_range, initial_offset, slice_qp, mb_qp, cbp, first_bit, modes;
    unsigned chroma_cbp, cb_qp, cr_qp, tail_bits, final_range, final_offset, ending;
    VlWide<4> cb_weights, cr_weights;
    std::string tail;
    VlWide<16> weights;
    std::array<Block, 14> blocks;
};

unsigned replay(Model& dut, const Source& source, unsigned stalls) {
    dut.rst = 1;
    dut.start_valid = dut.bit_valid = dut.accept_coefficients = dut.pixels_ready = 0;
    tick(dut);
    dut.rst = 0;
    dut.eval();
    check(dut.start_ready, "busy at original macroblock handoff");
    dut.seed_range = source.initial_range;
    dut.seed_offset = source.initial_offset;
    dut.slice_qpy = source.slice_qp;
    dut.mb_qpy = source.mb_qp;
    dut.coded_pattern = source.cbp;
    dut.weights = source.weights;
    dut.chroma_pattern = source.chroma_cbp;
    dut.cb_qp = source.cb_qp;
    dut.cr_qp = source.cr_qp;
    dut.cb_weights = source.cb_weights;
    dut.cr_weights = source.cr_weights;
    dut.modes = source.modes;
    dut.start_valid = 1;
    tick(dut);
    dut.start_valid = 0;

    unsigned pos = source.first_bit, seen_coefficients = 0, seen_pixels = 0, cycle = 0;
    bool offered = false;
    while (!dut.terminate_valid || seen_pixels != 12) {
        check(cycle < 50'000, "macroblock timed out");
        const bool more = pos < source.tail.size() * 4;
        offered |= more && cycle % (stalls + 1) == 0;
        dut.bit_valid = offered;
        if (more) {
            const unsigned nibble = std::stoul(source.tail.substr(pos / 4, 1), nullptr, 16);
            dut.bit_data = (nibble >> (3 - pos % 4)) & 1;
        }
        dut.accept_coefficients = cycle % (stalls + 1) == stalls;
        dut.pixels_ready = cycle % (stalls + 1) == 0;
        dut.eval();
        check(more || !dut.bit_ready, "CABAC exhausted original source bytes");
        if (dut.bit_valid && dut.bit_ready) {
            ++pos;
            offered = false;
        }
        if (dut.coefficient_valid) {
            check(seen_coefficients < source.blocks.size() && !dut.coefficient_error &&
                  dut.coefficient_index == seen_coefficients, "wrong coefficient block index or decode error");
            const Block& expected = source.blocks[seen_coefficients];
            const std::string block = std::to_string(seen_coefficients);
            check(dut.coefficient_coded == expected.coded && dut.significance == expected.significance &&
                  !(dut.levels != expected.levels), "residual differs at block " + block);
            check(pos - source.first_bit == expected.bits && dut.cod_range == expected.range &&
                  dut.cod_offset == expected.offset, "arithmetic state differs after block " + block);
            if (dut.coefficient_ready) ++seen_coefficients;
        }
        if (dut.pixels_valid) {
            check(!dut.pixels_error && dut.pixel_index == seen_pixels &&
                  dut.pixels_last == (seen_pixels == 11), "wrong reconstructed block index or error");
            const Block& block = source.blocks[seen_pixels + (seen_pixels < 4 ? 0 : 2)];
            if (dut.pixels != block.pixels) {
                for (unsigned i = 0; i < 64; ++i) {
                    const unsigned shift = 8 * (i % 4);
                    const unsigned actual = (dut.pixels[i / 4] >> shift) & 255;
                    const unsigned expected = (block.pixels[i / 4] >> shift) & 255;
                    if (actual != expected)
                        throw std::runtime_error("stock pixels differ at block " + std::to_string(seen_pixels) +
                                                 ", position " + std::to_string(i) + ", expected " +
                                                 std::to_string(expected) + ", received " + std::to_string(actual));
                }
            }
            if (dut.pixels_ready) ++seen_pixels;
        }
        tick(dut);
        ++cycle;
    }
    check(seen_coefficients == source.blocks.size(), "missing coefficient block");
    check(!dut.terminate_error && dut.end_of_slice == source.ending, "actual end-of-slice bin differs");
    check(pos - source.first_bit == source.tail_bits && dut.cod_range == source.final_range &&
          dut.cod_offset == source.final_offset, "arithmetic state differs after actual termination bin");
    return cycle;
}
}

int main(int argc, char** argv) try {
    check(argc == 3, "expected vectors and stall count");
    const unsigned stalls = std::stoi(argv[2]);
    std::ifstream input(argv[1]);
    check(bool(input), "could not open vectors");
    Model dut;
    Source source;
    unsigned index, count = 0, shortest = std::numeric_limits<unsigned>::max(), longest = 0;
    std::string weights, cb_weights, cr_weights, levels, pixels;
    while (input >> index >> source.initial_range >> source.initial_offset >> source.slice_qp >>
           source.mb_qp >> source.cbp >> source.first_bit >> weights >> source.modes >> source.chroma_cbp >>
           source.cb_qp >> source.cr_qp >> cb_weights >> cr_weights >> source.tail) {
        check(index == count, "original slice index differs");
        read_hex(weights, source.weights);
        read_hex(cb_weights, source.cb_weights);
        read_hex(cr_weights, source.cr_weights);
        for (Block& block : source.blocks) {
            input >> block.coded >> block.significance >> block.bits >> block.range >> block.offset >> levels >> pixels;
            check(bool(input), "incomplete original macroblock fixture");
            read_hex(levels, block.levels);
            read_hex(pixels, block.pixels);
        }
        input >> source.ending >> source.tail_bits >> source.final_range >> source.final_offset;
        check(bool(input), "missing actual end-bin reference");
        try {
            const unsigned cycles = replay(dut, source, stalls);
            shortest = std::min(shortest, cycles);
            longest = std::max(longest, cycles);
            ++count;
        } catch (const std::exception& error) {
            throw std::runtime_error("original slice " + std::to_string(index) + ": " + error.what());
        }
    }
    check(input.eof() && count == 89, "incomplete original Intra8 slice coverage");
    std::cout << count << ' ' << count * 14 << ' ' << count * 384 << ' ' << shortest << ' ' << longest << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
