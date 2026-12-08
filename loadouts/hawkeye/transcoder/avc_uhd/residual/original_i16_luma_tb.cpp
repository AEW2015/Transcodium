#ifdef SONY_CHROMA
#include "Voriginal_i16_chroma_tb.h"
#elif defined(SONY_MACROBLOCK)
#include "Voriginal_i16_macroblock_tb.h"
#else
#include "Voriginal_i16_luma_tb.h"
#endif

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

namespace {
#ifdef SONY_CHROMA
using Model = Voriginal_i16_chroma_tb;
constexpr unsigned block_count = 10, pixel_blocks = 8;
unsigned pixel_slot(unsigned index) { return index + 2; }
#elif defined(SONY_MACROBLOCK)
using Model = Voriginal_i16_macroblock_tb;
constexpr unsigned block_count = 27, pixel_blocks = 24;
unsigned pixel_slot(unsigned index) { return index + (index < 16 ? 1 : 3); }
#else
using Model = Voriginal_i16_luma_tb;
constexpr unsigned block_count = 16, pixel_blocks = 16;
unsigned pixel_slot(unsigned index) { return index; }
#endif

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
    unsigned coded, significance, bits, range, offset;
    VlWide<8> ac_levels;
    VlWide<4> pixels;
};

struct Source {
    unsigned initial_range, initial_offset, slice_qp, first_bit;
    std::string tail;
#if defined(SONY_CHROMA) || defined(SONY_MACROBLOCK)
    unsigned coded_pattern, cb_qp, cr_qp;
    VlWide<4> cb_weights, cr_weights;
#endif
#ifndef SONY_CHROMA
    unsigned mb_qp;
    VlWide<4> weights;
#endif
#if !defined(SONY_CHROMA) && !defined(SONY_MACROBLOCK)
    VlWide<8> dc_levels;
#endif
    std::array<Block, block_count> blocks;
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
#if defined(SONY_CHROMA) || defined(SONY_MACROBLOCK)
    dut.coded_pattern = source.coded_pattern;
    dut.cb_qp = source.cb_qp;
    dut.cr_qp = source.cr_qp;
    dut.cb_weights = source.cb_weights;
    dut.cr_weights = source.cr_weights;
#endif
#ifndef SONY_CHROMA
    dut.mb_qpy = source.mb_qp;
    dut.weights = source.weights;
#endif
#if !defined(SONY_CHROMA) && !defined(SONY_MACROBLOCK)
    dut.dc_levels = source.dc_levels;
#endif
    dut.start_valid = 1;
    tick(dut);
    dut.start_valid = 0;

    unsigned pos = source.first_bit, seen_ac = 0, seen_pixels = 0, cycle = 0;
    bool offered = false;
    while (seen_pixels != pixel_blocks) {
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
            check(seen_ac < source.blocks.size() && !dut.coefficient_error && dut.coefficient_index == seen_ac,
                  "wrong AC block index or decode error");
            const Block& expected = source.blocks[seen_ac];
            check(dut.coefficient_coded == expected.coded && dut.significance == expected.significance &&
                  !(dut.ac_levels != expected.ac_levels), "AC transform coefficients differ at block " + std::to_string(seen_ac));
            check(pos - source.first_bit == expected.bits && dut.cod_range == expected.range && dut.cod_offset == expected.offset,
                  "arithmetic state differs after block " + std::to_string(seen_ac));
            if (dut.coefficient_ready) ++seen_ac;
        }
        if (dut.pixels_valid) {
            check(!dut.pixels_error && dut.pixel_index == seen_pixels && dut.pixels_last == (seen_pixels + 1 == pixel_blocks) &&
                  !(dut.pixels != source.blocks[pixel_slot(seen_pixels)].pixels),
                  "stock FFmpeg pixels differ at block " + std::to_string(seen_pixels));
            if (dut.pixels_ready) ++seen_pixels;
        }
        tick(dut);
        ++cycle;
    }
    check(seen_ac == source.blocks.size(), "missing AC block");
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
    unsigned index, count = 0, longest = 0, shortest = std::numeric_limits<unsigned>::max();
    std::string weights, second_vector, ac_levels, pixels;
    while (input >> index >> source.initial_range >> source.initial_offset >> source.slice_qp) {
        check(index == count, "original slice index differs");
#ifdef SONY_CHROMA
        input >> source.coded_pattern >> source.first_bit >> source.cb_qp >> source.cr_qp >> weights >> second_vector >> source.tail;
        read_hex(weights, source.cb_weights);
        read_hex(second_vector, source.cr_weights);
#elif defined(SONY_MACROBLOCK)
        std::string third_vector;
        input >> source.coded_pattern >> source.first_bit >> source.mb_qp >> source.cb_qp >> source.cr_qp
              >> weights >> second_vector >> third_vector >> source.tail;
        read_hex(weights, source.weights);
        read_hex(second_vector, source.cb_weights);
        read_hex(third_vector, source.cr_weights);
#else
        input >> source.mb_qp >> source.first_bit >> weights >> second_vector >> source.tail;
        read_hex(weights, source.weights);
        read_hex(second_vector, source.dc_levels);
#endif
        for (Block& block : source.blocks) {
            input >> block.coded >> block.significance >> block.bits >> block.range >> block.offset >> ac_levels >> pixels;
            check(bool(input), "incomplete luma macroblock fixture");
            read_hex(ac_levels, block.ac_levels);
            read_hex(pixels, block.pixels);
        }
        try {
            const unsigned cycles = replay(dut, source, stalls);
            longest = std::max(longest, cycles);
            shortest = std::min(shortest, cycles);
            ++count;
        } catch (const std::exception& error) {
            throw std::runtime_error("original slice " + std::to_string(index) + ": " + error.what());
        }
    }
    check(input.eof() && count == 143, "incomplete Sony slice coverage");
    std::cout << count << ' ' << count * block_count << ' ' << count * pixel_blocks * 16 << ' ' << shortest << ' ' << longest << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
