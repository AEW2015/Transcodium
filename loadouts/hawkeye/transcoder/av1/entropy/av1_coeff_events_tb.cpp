#include "Vav1_coeff_events.h"
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using Event = std::array<int, 5>;
struct Coefficient {
    int index, x, y, level;
};
struct Block {
    int eob, chroma, sign_context, camera;
    bool bad_header = false;
    bool expect_error = false;
    std::vector<Coefficient> coefficients;
    std::vector<Event> events;
};

void require(bool valid, const std::string& message) {
    if (!valid) throw std::runtime_error(message);
}

class Runner {
    Vav1_coeff_events dut;
    uint32_t random = 0x6b490c52u;

    unsigned random_gap() {
        random = 1664525u * random + 1013904223u;
        return random >> 24;
    }

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    Event current_event() const {
        return {dut.symbol_kind, dut.symbol_context, dut.symbol_value, dut.symbol_alphabet, dut.symbol_chroma};
    }

public:
    uint64_t cycles = 0;
    uint64_t total_events = 0;
    uint64_t total_blocks = 0;
    uint64_t camera_blocks = 0;
    uint64_t camera_event_max = 0;
    uint64_t camera_cycle_sum = 0;

    void reset() {
        dut.clk = 0;
        dut.rst = 1;
        dut.block_valid = 0;
        dut.coeff_valid = 0;
        dut.symbol_ready = 0;
        dut.done_ready = 0;
        dut.eval();
        tick();
        dut.rst = 0;
        dut.eval();
        require(dut.block_ready && !dut.symbol_valid && !dut.done_valid, "reset left pending entropy state");
    }

    void reset_with_pending_event() {
        dut.block_valid = 1;
        dut.block_eob = 9;
        dut.block_error = 0;
        dut.block_chroma = 0;
        dut.block_dc_sign_context = 0;
        dut.eval();
        require(dut.block_ready, "test could not start pending block");
        tick();
        require(dut.symbol_valid && !dut.symbol_ready, "test failed to hold pending EOB event");
        reset();
    }

    void check(const Block& block, bool with_stalls) {
        const uint64_t begin = cycles;
        size_t coefficient = 0;
        size_t event = 0;
        bool header_pending = true;
        bool coeff_pending = false;
        bool symbol_stalled = false;
        bool done_stalled = false;
        Event held_event{};
        bool held_error = false;
        uint64_t after_last_symbol = 0;
        uint64_t completion_index = 0;

        dut.block_eob = block.eob;
        dut.block_error = block.bad_header;
        dut.block_chroma = block.chroma;
        dut.block_dc_sign_context = block.sign_context;
        bool complete = false;
        for (int cycle = 0; cycle < 150000 && !complete; ++cycle) {
            if (coefficient < block.coefficients.size() && !coeff_pending)
                coeff_pending = !with_stalls || random_gap() % 7 != 0;
            if (coeff_pending) {
                const auto& value = block.coefficients[coefficient];
                dut.coeff_level = static_cast<uint32_t>(value.level) & 0x1fffffu;
                dut.coeff_index = value.index;
                dut.coeff_x = value.x;
                dut.coeff_y = value.y;
                dut.coeff_last = value.index == 0;
            }
            dut.block_valid = header_pending;
            dut.coeff_valid = coeff_pending;
            dut.symbol_ready = !with_stalls || random_gap() % 5 != 0;
            dut.done_ready = !with_stalls || completion_index >= 3;
            dut.eval();

            if (symbol_stalled)
                require(dut.symbol_valid && current_event() == held_event, "entropy event changed while stalled");
            if (done_stalled)
                require(dut.done_valid && dut.done_error == held_error, "completion changed while stalled");
            if (dut.block_valid && dut.block_ready) header_pending = false;
            if (dut.coeff_valid && dut.coeff_ready) {
                coeff_pending = false;
                ++coefficient;
            }
            if (dut.symbol_valid && dut.symbol_ready) {
                const Event got = current_event();
                if (event >= block.events.size() || got != block.events[event]) {
                    std::cerr << "block " << total_blocks << " eob " << block.eob << " event " << event << " got";
                    for (int value : got) std::cerr << ' ' << value;
                    if (event < block.events.size()) {
                        std::cerr << ", expected";
                        for (int value : block.events[event]) std::cerr << ' ' << value;
                    }
                    std::cerr << '\n';
                    throw std::runtime_error("coefficient event differs from libaom");
                }
                ++event;
                after_last_symbol = cycles;
            }
            if (dut.done_valid) {
                require(!dut.symbol_valid && !dut.coeff_ready && !dut.block_ready, "completion fences did not close");
                require(dut.done_error == block.expect_error, "unexpected block completion status");
                if (dut.done_ready) complete = true;
                ++completion_index;
            }
            symbol_stalled = dut.symbol_valid && !dut.symbol_ready;
            held_event = current_event();
            done_stalled = dut.done_valid && !dut.done_ready;
            held_error = dut.done_error;
            tick();
        }
        require(complete && event == block.events.size() && coefficient == block.coefficients.size() &&
                 (!event || cycles > after_last_symbol), "missing accepted inputs, symbols, or completion");
        ++total_blocks;
        total_events += event;
        if (block.camera) {
            ++camera_blocks;
            camera_cycle_sum += cycles - begin;
            if (event > camera_event_max) camera_event_max = event;
        }
    }
};

std::vector<Block> read_vectors(const char* path) {
    std::ifstream input(path);
    std::vector<Block> vectors;
    for (char record; input >> record;) {
        require(record == 'B', "invalid oracle block start");
        Block block{};
        require(bool(input >> block.eob >> block.chroma >> block.sign_context >> block.camera), "bad oracle header");
        require(bool(input >> record), "missing coefficient writer output");
        while (record == 'C') {
            Coefficient coefficient{};
            require(bool(input >> coefficient.index >> coefficient.x >> coefficient.y >> coefficient.level >> record),
                    "bad coefficient oracle fixture");
            block.coefficients.push_back(coefficient);
        }
        while (record == 'S') {
            Event event{};
            require(bool(input >> event[0] >> event[1] >> event[2] >> event[3] >> event[4] >> record),
                    "bad symbol oracle fixture");
            block.events.push_back(event);
        }
        require(record == 'D' && block.coefficients.size() == static_cast<size_t>(block.eob), "incomplete oracle block");
        vectors.push_back(std::move(block));
    }
    require(input.eof() && !vectors.empty(), "missing oracle vectors");
    return vectors;
}
}  // namespace

int main(int argc, char** argv) try {
    require(argc == 3, "usage: replay fixture 0|1 (stalls)");
    const bool with_stalls = std::stoi(argv[2]) != 0;
    const auto vectors = read_vectors(argv[1]);
    Runner runner;
    runner.reset();
    runner.reset_with_pending_event();
    for (const auto& block : vectors) runner.check(block, with_stalls);
    Block malformed{};
    malformed.eob = 1025;
    malformed.expect_error = true;
    runner.check(malformed, with_stalls);
    malformed.eob = 0;
    malformed.bad_header = true;
    runner.check(malformed, with_stalls);
    malformed.bad_header = false;
    malformed.eob = 1;
    malformed.coefficients.push_back({0, 0, 0, 0});
    malformed.events.push_back(vectors[6].events.front());
    runner.check(malformed, with_stalls);
    runner.check(vectors[7], with_stalls);
    std::cout << "blocks=" << runner.total_blocks << " events=" << runner.total_events << " cycles=" << runner.cycles
              << " camera_blocks=" << runner.camera_blocks << " camera_max_events=" << runner.camera_event_max
              << " camera_cycles=" << runner.camera_cycle_sum << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
