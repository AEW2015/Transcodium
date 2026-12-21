#include "Vav1_two_tile_obu.h"

#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

static void check(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

struct Bench {
    Vav1_two_tile_obu dut;

    Bench() {
        dut.clk = 0;
        dut.rst = 1;
        dut.start_valid = 0;
        dut.out_ready = 0;
        dut.prefix_valid = 0;
        dut.tile0_valid = 0;
        dut.tile1_valid = 0;
        dut.done_ready = 0;
        tick();
        dut.rst = 0;
    }

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

    void start(unsigned prefix, unsigned tile0, unsigned tile1) {
        dut.prefix_bytes = prefix;
        dut.tile0_bytes = tile0;
        dut.tile1_bytes = tile1;
        dut.start_valid = 1;
        dut.eval();
        check(dut.start_ready, "assembler failed to accept an idle frame");
        tick();
        dut.start_valid = 0;
    }

    void finish(bool error) {
        for (int stall = 0; stall < 4; ++stall) {
            check(dut.done_valid && dut.frame_error == error && !dut.out_valid && !dut.start_ready,
                  "frame status did not respect its completion fence");
            tick();
        }
        dut.done_ready = 1;
        tick();
        dut.done_ready = 0;
    }

    void data(const std::array<std::string, 3>& inputs, std::ofstream& output, bool truncate = false) {
        std::array<size_t, 3> consumed{};
        std::array<bool, 3> pending{};
        bool stalled = false, last_seen = false, held_last = false;
        uint8_t held_byte = 0;
        for (unsigned cycle = 0; cycle < 200000 && !dut.done_valid; ++cycle) {
            const std::array<unsigned, 3> interval{7, 11, 13};
            for (unsigned i = 0; i < pending.size(); ++i)
                if (consumed[i] < inputs[i].size() && cycle % interval[i] != 0) pending[i] = true;
            dut.prefix_valid = pending[0];
            dut.tile0_valid = pending[1];
            dut.tile1_valid = pending[2];
            dut.tile0_last = (truncate ? consumed[1] == 0 : consumed[1] + 1 == inputs[1].size());
            dut.tile1_last = consumed[2] + 1 == inputs[2].size();
            if (dut.prefix_valid) dut.prefix_byte = inputs[0][consumed[0]];
            if (dut.tile0_valid) dut.tile0_byte = inputs[1][consumed[1]];
            if (dut.tile1_valid) dut.tile1_byte = inputs[2][consumed[2]];
            dut.out_ready = cycle % 5 != 2;
            dut.eval();
            if (stalled)
                check(dut.out_valid && dut.out_byte == held_byte && dut.out_last == held_last, "stalled output changed");
            const std::array<bool, 3> ready{dut.prefix_ready != 0, dut.tile0_ready != 0, dut.tile1_ready != 0};
            for (unsigned i = 0; i < pending.size(); ++i) {
                if (ready[i] && pending[i]) {
                    ++consumed[i];
                    pending[i] = false;
                }
            }
            if (dut.out_valid && dut.out_ready) {
                check(!last_seen, "output continued after final byte");
                last_seen = dut.out_last;
                if (!truncate) output.put(static_cast<char>(dut.out_byte));
            }
            stalled = dut.out_valid && !dut.out_ready;
            held_byte = dut.out_byte;
            held_last = dut.out_last;
            tick();
        }
        check(last_seen != truncate, "frame boundary disagrees with the supplied tile lengths");
        if (!truncate) {
            for (size_t input = 0; input < inputs.size(); ++input)
                check(consumed[input] == inputs[input].size(), "frame did not consume its complete inputs");
        }
        finish(truncate);
    }
};

int main(int argc, char** argv) try {
    check(argc == 3, "expected fixture and reconstructed frame output");
    std::ifstream fixture(argv[1], std::ios::binary);
    std::ofstream output(argv[2], std::ios::binary);
    check(fixture && output, "could not open frame test files");
    Bench bench;
    for (const auto& invalid : std::array<std::array<unsigned, 3>, 4>{{{0, 1, 1}, {1, 0, 1}, {1, 32769, 1}, {255, 32768, 32768}}}) {
        bench.start(invalid[0], invalid[1], invalid[2]);
        bench.finish(true);
    }
    bench.start(1, 2, 1);
    bench.data({"P", "AB", "C"}, output, true);
    unsigned count = 0;
    for (int prefix; (prefix = fixture.get()) != EOF;) {
        const int low0 = fixture.get(), high0 = fixture.get(), low1 = fixture.get(), high1 = fixture.get();
        check(high0 >= 0 && high1 >= 0, "truncated frame declaration");
        const unsigned tile0 = unsigned(low0 + 256 * high0), tile1 = unsigned(low1 + 256 * high1);
        std::array<std::string, 3> bytes{std::string(prefix, '\0'), std::string(tile0, '\0'), std::string(tile1, '\0')};
        for (auto& block : bytes) check(bool(fixture.read(block.data(), block.size())), "truncated fixture payload");
        bench.start(prefix, tile0, tile1);
        bench.data(bytes, output);
        ++count;
    }
    check(count && output, "failed to produce test frame OBUs");
    std::cout << count << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
