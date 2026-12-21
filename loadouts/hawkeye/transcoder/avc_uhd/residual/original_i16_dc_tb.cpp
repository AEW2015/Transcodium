#include "Voriginal_i16_dc_tb.h"

#include <array>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
void check(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}

void tick(Voriginal_i16_dc_tb& dut) {
    dut.clk = 0;
    dut.eval();
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

struct Source {
    unsigned index, initial_range, initial_offset, qp, first_bit;
    unsigned cbf, mask, last, map_bits, map_range, map_offset;
    unsigned level_bits, level_range, level_offset;
    std::array<int, 16> levels;
    std::string tail;
};

class Driver {
    Voriginal_i16_dc_tb& dut;
    const Source& source;
    const unsigned max_stalls;
    unsigned cycle = 0;
    unsigned pos;
    bool offered = false;

public:
    Driver(Voriginal_i16_dc_tb& model, const Source& metadata, unsigned stalls)
        : dut(model), source(metadata), max_stalls(stalls), pos(metadata.first_bit) {}

    void tick_bit() {
        check(cycle < 10'000, "map/level sequence timed out");
        const bool more = pos < source.tail.size() * 4;
        offered |= more && cycle % (max_stalls + 1) == 0;
        dut.bit_valid = offered;
        if (more) {
            const unsigned nibble = std::stoul(source.tail.substr(pos / 4, 1), nullptr, 16);
            dut.bit_data = (nibble >> (3 - pos % 4)) & 1;
        }
        dut.eval();
        check(more || !dut.bit_ready, "CABAC asked for bits outside the bounded source tail");
        if (dut.bit_valid && dut.bit_ready) {
            ++pos;
            offered = false;
        }
        tick(dut);
        ++cycle;
    }

    unsigned bits() const { return pos - source.first_bit; }

    void start() {
        dut.rst = 1;
        dut.seed_valid = dut.bit_valid = dut.map_start = dut.map_accept = dut.level_start = dut.level_accept = 0;
        tick(dut);
        dut.rst = 0;
        dut.eval();
        check(dut.seed_ready, "CABAC engine busy at seed load");
        dut.seed_range = source.initial_range;
        dut.seed_offset = source.initial_offset;
        dut.slice_qpy = source.qp;
        dut.seed_valid = 1;
        tick(dut);
        dut.seed_valid = 0;
    }

    unsigned map() {
        check(dut.map_ready, "significance stage backpressured input");
        dut.map_start = 1;
        tick_bit();
        dut.map_start = 0;
        while (!dut.map_valid) tick_bit();
        for (unsigned i = 0; i <= max_stalls; ++i) {
            check(dut.map_valid && !dut.map_error && dut.map_coded == source.cbf &&
                  dut.map_significant == source.mask && dut.map_last == source.last, "CBF or significance map differs");
            check(bits() == source.map_bits && dut.cod_range == source.map_range && dut.cod_offset == source.map_offset,
                  "arithmetic state differs at the end of the map");
            unsigned count = 0;
            for (unsigned idx = 0; idx < 16; ++idx) count += (source.mask >> idx) & 1;
            check(dut.map_nonzero == count, "wrong nonzero coefficient count");
            if (i < max_stalls) tick_bit();
        }
        const unsigned mask = dut.map_significant;
        dut.map_accept = 1;
        tick_bit();
        dut.map_accept = 0;
        return mask;
    }

    int level(unsigned eq1, unsigned gt1) {
        check(dut.level_ready, "level stage backpressured input");
        dut.level_eq1 = eq1;
        dut.level_gt1 = gt1;
        dut.level_start = 1;
        tick_bit();
        dut.level_start = 0;
        while (!dut.level_valid) tick_bit();
        const int value = static_cast<int16_t>(dut.level_value);
        for (unsigned i = 0; i <= max_stalls; ++i) {
            check(dut.level_valid && !dut.level_error && static_cast<int16_t>(dut.level_value) == value,
                  "signed level output was rejected or changed while stalled");
            if (i < max_stalls) tick_bit();
        }
        dut.level_accept = 1;
        tick_bit();
        dut.level_accept = 0;
        return value;
    }
};
}

int main(int argc, char** argv) try {
    if (argc != 3 && (argc != 4 || std::string(argv[3]) != "--ac"))
        throw std::runtime_error("expected vectors file, stall count, and optional --ac");
    const bool ac = argc == 4;
    std::ifstream input(argv[1]);
    const unsigned stalls = std::stoi(argv[2]);
    check(bool(input), "could not open source vectors");
    Voriginal_i16_dc_tb dut;
    unsigned blocks = 0, coefficients = 0, bits = 0;
    Source source;
    while (input >> source.index >> source.initial_range >> source.initial_offset >> source.qp >> source.first_bit >>
           source.cbf >> source.mask >> source.last >> source.map_bits >> source.map_range >> source.map_offset >>
           source.level_bits >> source.level_range >> source.level_offset) {
        for (int& coefficient : source.levels) input >> coefficient;
        input >> source.tail;
        check(bool(input) && !source.tail.empty(), "truncated source vector");
        try {
            Driver decoder(dut, source, stalls);
            decoder.start();
            const unsigned map = decoder.map();
            std::array<int, 16> observed{};
            unsigned eq1 = 0, gt1 = 0;
            for (int scan = 15; scan >= 0; --scan) {
                if ((map >> scan) & 1) {
                    observed[scan] = decoder.level(eq1, gt1);
                    const unsigned magnitude = std::abs(observed[scan]);
                    eq1 += magnitude == 1;
                    gt1 += magnitude > 1;
                    ++coefficients;
                }
            }
            check(observed == source.levels, "signed levels differ in scan order");
            check(decoder.bits() == source.level_bits && dut.cod_range == source.level_range && dut.cod_offset == source.level_offset,
                  "arithmetic state differs after the last signed level");
            std::cout << "L " << source.index;
            for (int value : observed) std::cout << ' ' << value;
            std::cout << '\n';
            bits += decoder.bits();
            ++blocks;
        } catch (const std::exception& error) {
            throw std::runtime_error("source block " + std::to_string(source.index) + ": " + error.what());
        }
    }
    check(input.eof() && blocks > 0, "source vectors did not parse");
    std::cout << "AVC_ORIGINAL_I16_" << (ac ? "AC" : "DC") << "_PASS blocks=" << blocks << " coefficients=" << coefficients
              << " tail_bits=" << bits << " stalls=" << stalls << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
