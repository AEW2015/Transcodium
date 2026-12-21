#include "Vav1_camera_prefix_obu_tb.h"
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>

namespace {
using Fields = std::array<uint8_t, 12>;

void require(bool condition, const char* reason) {
    if (!condition) throw std::runtime_error(reason);
}

unsigned read_size(std::ifstream& file) {
    const int low = file.get(), high = file.get();
    require(low >= 0 && high >= 0, "truncated fixture tile length");
    return unsigned(low + 256 * high);
}

class Bench {
    Vav1_camera_prefix_obu_tb dut;
    std::mt19937 random{24439};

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

public:
    uint64_t output_stall_cycles = 0;

    Bench() {
        dut.clk = 0;
        dut.rst = 1;
        dut.start_valid = 0;
        dut.out_ready = 0;
        dut.tile0_valid = 0;
        dut.tile1_valid = 0;
        dut.done_ready = 0;
        dut.eval();
        tick();
        dut.rst = 0;
    }

    void check(const Fields& fields, const std::array<std::string, 2>& tiles, std::ofstream& output) {
        configure(fields);
        dut.tile0_bytes = tiles[0].size();
        dut.tile1_bytes = tiles[1].size();
        dut.start_valid = 1;
        dut.eval();
        require(dut.start_ready, "joined path failed to accept an idle frame");
        tick();
        dut.start_valid = 0;
        // The producer and assembler must preserve the metadata accepted at start.
        configure({255, 127, 1, 1, 1, 63, 63, 63, 63, 7, 1, 1});
        dut.tile0_bytes = 7;
        dut.tile1_bytes = 13;

        std::array<size_t, 2> consumed{};
        std::array<bool, 2> pending{};
        bool stalled = false, held_last = false, saw_last = false;
        uint8_t held_byte = 0;
        for (unsigned cycle = 0; cycle < 200000 && !dut.done_valid; ++cycle) {
            for (size_t index = 0; index < tiles.size(); ++index) {
                if (consumed[index] < tiles[index].size() && random() % 5 != 0) pending[index] = true;
            }
            dut.tile0_valid = pending[0];
            dut.tile1_valid = pending[1];
            if (pending[0]) dut.tile0_byte = tiles[0][consumed[0]];
            if (pending[1]) dut.tile1_byte = tiles[1][consumed[1]];
            dut.tile0_last = consumed[0] + 1 == tiles[0].size();
            dut.tile1_last = consumed[1] + 1 == tiles[1].size();
            dut.out_ready = random() % 4 != 0;
            dut.eval();
            require(!dut.start_ready, "another frame entered before retirement");
            if (stalled)
                require(dut.out_valid && dut.out_byte == held_byte && dut.out_last == held_last, "stalled OBU byte changed");
            const std::array<bool, 2> ready{dut.tile0_ready != 0, dut.tile1_ready != 0};
            for (size_t index = 0; index < tiles.size(); ++index) {
                if (pending[index] && ready[index]) {
                    pending[index] = false;
                    ++consumed[index];
                }
            }
            if (dut.out_valid && dut.out_ready) {
                require(!saw_last, "OBU output continued after its last byte");
                saw_last = dut.out_last;
                output.put(static_cast<char>(dut.out_byte));
            }
            stalled = dut.out_valid && !dut.out_ready;
            output_stall_cycles += stalled;
            held_byte = dut.out_byte;
            held_last = dut.out_last;
            tick();
        }
        require(saw_last && consumed[0] == tiles[0].size() && consumed[1] == tiles[1].size(), "frame lost tile bytes");
        dut.out_ready = 0;
        dut.tile0_valid = 0;
        dut.tile1_valid = 0;
        for (int stall = 0; stall < 3; ++stall) {
            dut.eval();
            require(dut.done_valid && !dut.frame_error && !dut.out_valid && !dut.start_ready,
                    "frame status was incorrect or changed through its fence");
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
    require(argc == 3, "expected joined fixture and reconstructed frame output");
    std::ifstream fixture(argv[1], std::ios::binary);
    std::ofstream output(argv[2], std::ios::binary);
    require(fixture && output, "could not open joined frame test files");
    Bench bench;
    unsigned frames = 0;
    Fields fields{};
    while (fixture.read(reinterpret_cast<char*>(fields.data()), fields.size())) {
        const unsigned size0 = read_size(fixture), size1 = read_size(fixture);
        std::array<std::string, 2> tiles{std::string(size0, '\0'), std::string(size1, '\0')};
        for (auto& tile : tiles) require(bool(fixture.read(tile.data(), tile.size())), "truncated tile fixture payload");
        bench.check(fields, tiles, output);
        ++frames;
    }
    require(fixture.eof() && fixture.gcount() == 0 && frames && output && bench.output_stall_cycles,
            "joined frame replay did not complete");
    std::cout << frames << ' ' << bench.output_stall_cycles << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
