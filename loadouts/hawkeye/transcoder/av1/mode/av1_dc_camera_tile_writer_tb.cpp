#include "Vav1_dc_camera_tile_writer.h"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

struct Event {
    unsigned kind, size32, chroma, context, value, alphabet;
};

int main(int argc, char **argv) {
    if (argc < 3 || argc % 2 == 0) return 2;
    Vav1_dc_camera_tile_writer dut;
    uint64_t cycles = 0;
    const auto cycle = [&]() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        if (dut.tile_error) throw std::runtime_error("tile reported an error");
        if (++cycles > 150000000) throw std::runtime_error("tile timed out");
    };
    dut.clk = 0;
    dut.rst = 1;
    dut.tile_init_valid = 0;
    dut.coeff_block_finish_valid = 0;
    dut.in_valid = 0;
    dut.out_ready = 0;
    dut.eval();
    cycle();
    dut.rst = 0;
    dut.tile_enable_update = 1;
    for (int arg = 1; arg < argc; arg += 2) {
        std::ifstream input(argv[arg]);
        if (!input) throw std::runtime_error("missing coefficient events");
        dut.tile_init_valid = 1;
        dut.eval();
        if (!dut.tile_init_ready) throw std::runtime_error("tile not ready");
        const auto start = cycles;
        cycle();
        dut.tile_init_valid = 0;
        unsigned blocks = 0, planes = 0, events = 0;
        const auto finish_block = [&]() {
            if (planes != 3 || blocks >= 1020) throw std::runtime_error("bad plane sequence");
            dut.coeff_block_finish_valid = 1;
            dut.eval();
            while (!dut.coeff_block_finish_ready) cycle();
            cycle();
            dut.coeff_block_finish_valid = 0;
            ++blocks;
            planes = 0;
        };
        char marker;
        Event event;
        while (input >> marker >> event.kind >> event.size32 >> event.chroma >>
               event.context >> event.value >> event.alphabet) {
            if (marker != 'S') throw std::runtime_error("bad coefficient input");
            if (event.kind == 7) {
                if (planes && !event.chroma) finish_block();
                if (event.size32 != (planes == 0) || event.chroma != (planes != 0))
                    throw std::runtime_error("bad transform plane");
                ++planes;
            }
            if (!planes || blocks >= 1020) throw std::runtime_error("missing leaf boundary");
            dut.in_kind = event.kind;
            dut.in_size32 = event.size32;
            dut.in_chroma = event.chroma;
            dut.in_context = event.context;
            dut.in_value = event.value;
            dut.in_alphabet = event.alphabet;
            dut.in_valid = 1;
            dut.eval();
            while (!dut.in_ready) cycle();
            const unsigned quadrant = blocks % 4;
            const unsigned sb = blocks / 4;
            if (!dut.coeff_block_active || dut.block_y != 2 * (sb / 15) + quadrant / 2 ||
                dut.block_x != 2 * (sb % 15) + quadrant % 2)
                throw std::runtime_error("unexpected coefficient leaf position");
            cycle();
            dut.in_valid = 0;
            ++events;
            if (events % 21 == 0) cycle();
        }
        if (!input.eof()) throw std::runtime_error("coefficient input truncated");
        finish_block();
        if (blocks != 1020) throw std::runtime_error("bad number of leaves");
        while (!dut.out_valid) cycle();
        const unsigned length = dut.tile_length;
        const auto drain_start = cycles;
        std::vector<char> bytes;
        for (;;) {
            const unsigned stall = (bytes.size() * 13 + 1) % 4;
            const uint8_t byte = dut.out_byte;
            const bool last = dut.out_last;
            for (unsigned tick = 0; tick < stall; ++tick) {
                cycle();
                if (!dut.out_valid || dut.out_byte != byte || dut.out_last != last ||
                    dut.tile_length != length)
                    throw std::runtime_error("tile drain changed under stall");
            }
            bytes.push_back(static_cast<char>(byte));
            dut.out_ready = 1;
            cycle();
            dut.out_ready = 0;
            dut.eval();
            if (last) break;
            if (!dut.out_valid) throw std::runtime_error("missing tile byte");
        }
        if (bytes.size() != length || !dut.tile_init_ready)
            throw std::runtime_error("tile byte count mismatch");
        std::ofstream output(argv[arg + 1], std::ios::binary);
        output.write(bytes.data(), bytes.size());
        if (!output) throw std::runtime_error("tile output failed");
        std::cout << blocks << ' ' << events << ' ' << bytes.size() << ' '
                  << drain_start - start << ' ' << cycles - drain_start << '\n';
    }
    dut.final();
}
