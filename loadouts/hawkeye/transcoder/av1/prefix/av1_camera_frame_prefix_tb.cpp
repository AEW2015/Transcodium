#include "Vav1_camera_frame_prefix.h"
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>

namespace {
using Fields = std::array<unsigned, 12>;

void require(bool correct, const char* message) {
    if (!correct) throw std::runtime_error(message);
}

class Bench {
    Vav1_camera_frame_prefix dut;
    std::mt19937 random{93761};

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

    void configure(const Fields& fields) {
        dut.base_qindex = fields[0];
        dut.order_hint = fields[1];
        dut.disable_cdf_update = fields[2];
        dut.disable_frame_end_update_cdf = fields[3];
        dut.context_update_tile_id = fields[4];
        dut.loop_filter_y_vertical = fields[5];
        dut.loop_filter_y_horizontal = fields[6];
        dut.loop_filter_u = fields[7];
        dut.loop_filter_v = fields[8];
        dut.loop_filter_sharpness = fields[9];
        dut.loop_filter_delta_enabled = fields[10];
        dut.reduced_tx_set = fields[11];
    }

    void start(const Fields& fields) {
        require(dut.start_ready && !dut.out_valid && !dut.done_valid, "prefix stage did not retire its previous frame");
        configure(fields);
        dut.start_valid = 1;
        dut.eval();
        tick();
        dut.start_valid = 0;
        // The accepted fields must be latched independently of future inputs.
        configure({255, 127, 1, 1, 1, 63, 63, 63, 63, 7, 1, 1});
        dut.eval();
    }

public:
    void reset() {
        dut.clk = 0;
        dut.rst = 1;
        dut.start_valid = 0;
        dut.out_ready = 0;
        dut.done_ready = 0;
        dut.eval();
        tick();
        dut.rst = 0;
        dut.eval();
        require(dut.start_ready && !dut.out_valid && !dut.done_valid && !dut.prefix_error,
                "reset did not flush the prefix");
    }

    void reset_stalled() {
        start({120, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0});
        require(dut.out_valid && !dut.out_ready, "reset stimulus failed to hold a prefix byte");
        reset();
    }

    void check(const Fields& fields, const std::string& expected) {
        const bool error = expected == "E";
        const unsigned count = error ? 0 : expected.size() / 2;
        start(fields);
        require(dut.prefix_bytes == count && !dut.start_ready, "latched prefix length is incorrect");
        unsigned index = 0;
        unsigned held_byte = 0;
        bool held_last = false;
        bool stalled = false;
        while (index < count) {
            dut.out_ready = random() % 4 != 0;
            dut.eval();
            require(dut.out_valid && !dut.done_valid && !dut.prefix_error && dut.prefix_bytes == count,
                    "prefix output dropped under backpressure");
            if (stalled) require(dut.out_byte == held_byte && dut.out_last == held_last, "stalled prefix changed");
            if (dut.out_ready) {
                const unsigned next = std::stoul(expected.substr(index * 2, 2), nullptr, 16);
                if (dut.out_byte != next) {
                    std::cerr << "prefix byte " << index << " actual=" << unsigned(dut.out_byte)
                              << " expected=" << next << " qindex=" << fields[0] << '\n';
                    throw std::runtime_error("prefix bytes differ from the oracle");
                }
                ++index;
                require(dut.out_last == (index == count), "incorrect last prefix byte");
            }
            stalled = !dut.out_ready;
            held_byte = dut.out_byte;
            held_last = dut.out_last;
            tick();
        }
        dut.out_ready = 0;
        dut.done_ready = 0;
        for (unsigned cycle = 0; cycle < 3; ++cycle) {
            dut.eval();
            require(dut.done_valid && dut.prefix_error == error && !dut.out_valid && !dut.start_ready,
                    "prefix completion was missing or changed while stalled");
            tick();
        }
        dut.done_ready = 1;
        dut.eval();
        tick();
        dut.done_ready = 0;
    }
};
}  // namespace

int main(int argc, char** argv) try {
    require(argc == 2, "usage: replay <prefix-fixture.txt>");
    std::ifstream data(argv[1]);
    require(bool(data), "could not read prefix fixtures");
    Bench bench;
    bench.reset();
    bench.reset_stalled();
    unsigned cases = 0;
    Fields fields{};
    while (data >> fields[0]) {
        for (unsigned i = 1; i < fields.size(); ++i) require(bool(data >> fields[i]), "bad fixture fields");
        std::string expected;
        require(bool(data >> expected), "missing expected prefix bytes");
        bench.check(fields, expected);
        ++cases;
    }
    require(data.eof() && cases > 0, "prefix fixtures did not complete");
    std::cout << cases << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
