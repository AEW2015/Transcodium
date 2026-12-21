#include "Vav1_tile_range_writer.h"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

class Replay {
public:
    Replay() {
        dut.rst = 1;
        dut.in_valid = 0;
        dut.out_ready = 0;
        tick();
        dut.rst = 0;
        tick();
    }

    void send(bool finish, unsigned before = 0, unsigned after = 0, unsigned symbol = 0, unsigned alphabet = 2) {
        dut.finish = finish;
        dut.icdf_before = before;
        dut.icdf_after = after;
        dut.symbol_index = symbol;
        dut.alphabet_size = alphabet;
        dut.in_valid = 1;
        dut.eval();
        unsigned wait = 0;
        while (!dut.in_ready) {
            if (++wait > 100 || dut.error || dut.out_valid) throw std::runtime_error("writer stopped accepting symbols");
            tick();
        }
        tick();
        dut.in_valid = 0;
    }

    void drain(std::ostream &stream, unsigned length, const std::string &golden) {
        unsigned written = 0;
        for (unsigned elapsed = 0; elapsed < length * 4 + 100; ++elapsed) {
            dut.out_ready = elapsed % 5 != 2;
            dut.eval();
            if (dut.error) throw std::runtime_error("range writer rejected the tile");
            bool complete = false;
            if (dut.out_valid && dut.out_ready) {
                if (written >= length || dut.tile_length != length ||
                    dut.out_byte != std::stoul(golden.substr(written * 2, 2), nullptr, 16))
                    throw std::runtime_error("range writer output differs from libaom");
                stream.put(static_cast<char>(dut.out_byte));
                ++written;
                complete = dut.out_last;
                if (complete != (written == length)) throw std::runtime_error("unexpected end of tile");
            }
            tick();
            if (complete) return;
        }
        throw std::runtime_error("tile drain timed out");
    }

    uint64_t cycles = 0;

private:
    Vav1_tile_range_writer dut;

    void tick() {
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
        ++cycles;
    }
};

int main(int argc, char **argv) try {
    if (argc != 3) throw std::runtime_error("expected token trace and tile output prefix");
    std::ifstream input(argv[1]);
    Replay replay;
    uint64_t start = 0;
    unsigned tile = 0, symbols = 0;
    bool open = false;
    for (char event; input >> event;) {
        if (event == 'T' && !open) {
            start = replay.cycles;
            symbols = 0;
            open = true;
        } else if (event == 'S' && open) {
            unsigned before, after, value, alphabet;
            if (!(input >> before >> after >> value >> alphabet)) throw std::runtime_error("invalid symbol trace");
            replay.send(false, before, after, value, alphabet);
            ++symbols;
        } else if (event == 'E' && open) {
            unsigned size;
            std::string golden;
            if (!(input >> size >> golden) || golden.size() != 2 * size) throw std::runtime_error("invalid tile trace");
            std::ofstream output(argv[2] + std::to_string(tile) + ".bin", std::ios::binary);
            replay.send(true);
            replay.drain(output, size, golden);
            if (!output) throw std::runtime_error("could not save tile");
            std::cout << tile++ << ' ' << symbols << ' ' << size << ' ' << replay.cycles - start << '\n';
            open = false;
        } else {
            throw std::runtime_error("unexpected range trace event");
        }
    }
    if (open || tile == 0) throw std::runtime_error("incomplete range trace");
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
