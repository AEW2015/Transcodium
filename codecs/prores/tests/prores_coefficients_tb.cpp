#include "Vprores_coefficients.h"

#include <algorithm>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <map>
#include <optional>
#include <random>
#include <stdexcept>
#include <utility>
#include <vector>

using Decoder = Vprores_coefficients;
using Coefficient = std::pair<unsigned, int16_t>;

struct Trial {
    unsigned group, log2_blocks, status;
    std::vector<uint8_t> payload;
    std::vector<Coefficient> expected;
};

struct Counts {
    uint64_t planes = 0, accepted_words = 0, coefficients = 0, cycles = 0, stalls = 0;
    unsigned longest_component_cycles = 0;
};

static void require(bool value, const char* description) {
    if (!value) throw std::runtime_error(description);
}

static unsigned u8(std::istream& stream) {
    const int byte = stream.get();
    require(byte >= 0, "truncated binary case");
    return unsigned(byte);
}

static unsigned u16(std::istream& stream) {
    const unsigned lo = u8(stream);
    return lo | (u8(stream) << 8);
}

static Trial read_case(std::istream& file) {
    Trial trial{};
    trial.group = u16(file);
    trial.log2_blocks = u8(file);
    trial.status = u8(file);
    trial.payload.resize(u16(file));
    trial.expected.resize(u16(file));
    for (auto& byte : trial.payload) byte = uint8_t(u8(file));
    for (auto& coefficient : trial.expected) {
        coefficient.first = u16(file);
        coefficient.second = int16_t(u16(file));
    }
    return trial;
}

static void tick(Decoder& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static void reset(Decoder& dut) {
    dut.rst = 1;
    dut.start_valid = 0;
    dut.in_valid = 0;
    dut.coeff_ready = 0;
    dut.done_ready = 0;
    tick(dut);
    dut.rst = 0;
    dut.eval();
    require(!dut.in_ready && !dut.coeff_valid && !dut.done_valid && dut.start_ready, "reset leaked state");
}

static void submit(Decoder& dut, unsigned log2_blocks) {
    require(dut.start_ready, "decoder did not return to idle");
    dut.log2_blocks = log2_blocks;
    dut.start_valid = 1;
    tick(dut);
    dut.start_valid = 0;
}

static void reset_when_coefficient_held(Decoder& dut) {
    submit(dut, 1);
    dut.in_word = 0x82000000; // Zero first DC and a zero delta, followed by padding.
    dut.in_bytes = 2;
    dut.in_valid = 1;
    dut.in_last = 1;
    dut.coeff_ready = 0;
    tick(dut);
    dut.in_valid = 0;
    for (unsigned cycle = 0; cycle < 10 && !dut.coeff_valid; ++cycle) tick(dut);
    require(dut.coeff_valid, "reset test did not reach held coefficient");
    reset(dut);
}

static void replay(Decoder& dut, const Trial& trial, bool stalled, std::mt19937& rng, Counts& totals) {
    std::optional<Coefficient> held;
    unsigned position = 0, output = 0, wait_done = 0, bytes = 0;
    bool offer = false;
    submit(dut, trial.log2_blocks);
    for (unsigned cycle = 1; cycle <= 16 * trial.payload.size() + 100; ++cycle) {
        if (!offer && position < trial.payload.size() && (!stalled || rng() % 5 != 0)) {
            const unsigned limit = stalled ? 1 + rng() % 4 : 4;
            bytes = std::min<unsigned>(limit, trial.payload.size() - position);
            offer = true;
        }
        dut.in_valid = offer;
        dut.in_word = 0xB2C3D4E5;
        for (unsigned i = 0; offer && i < bytes; ++i) {
            const unsigned shift = 24 - 8 * i;
            dut.in_word = (dut.in_word & ~(uint32_t(255) << shift))
                        | (uint32_t(trial.payload[position + i]) << shift);
        }
        // Exercise both invalid ends of the byte-count range.
        dut.in_bytes = trial.status == 2 ? trial.payload.front() : bytes;
        dut.in_last = position + bytes == trial.payload.size();
        dut.coeff_ready = !stalled || rng() % 5 != 0;
        dut.done_ready = !stalled || wait_done >= 3;
        dut.eval();
        if (offer && dut.in_ready) {
            position += bytes;
            offer = false;
            ++totals.accepted_words;
        }
        const Coefficient visible = {dut.coeff_index, int16_t(dut.coeff_value)};
        if (held) require(dut.coeff_valid && *held == visible, "coefficient changed under backpressure");
        if (dut.coeff_valid) {
            require(output < trial.expected.size(), "extra coefficient");
            if (trial.expected[output] != visible) {
                std::cerr << "group " << trial.group << " plane " << totals.planes << " entry " << output
                          << " received " << visible.first << ':' << visible.second << " expected "
                          << trial.expected[output].first << ':' << trial.expected[output].second << '\n';
                throw std::runtime_error("VLC coefficient differs");
            }
            if (dut.coeff_ready) {
                ++output;
                held.reset();
            } else {
                held = visible;
                ++totals.stalls;
            }
        }
        if (wait_done) require(dut.done_valid, "completion withdrawn under backpressure");
        if (dut.done_valid) {
            if (dut.done_status != trial.status) {
                std::cerr << "group " << trial.group << " plane " << totals.planes
                          << " received status " << unsigned(dut.done_status)
                          << " expected " << trial.status << '\n';
                throw std::runtime_error("wrong completion status");
            }
            require(output == trial.expected.size(), "early terminal completion");
            if (trial.status == 0) require(position == trial.payload.size(), "input ended too early");
            ++wait_done;
            if (dut.done_ready) {
                tick(dut);
                ++totals.planes;
                totals.coefficients += output;
                totals.cycles += cycle;
                totals.longest_component_cycles = std::max(totals.longest_component_cycles, cycle);
                return;
            }
        }
        tick(dut);
    }
    throw std::runtime_error("decoder did not complete a bounded component");
}

int main(int argc, char** argv) try {
    require(argc == 2, "usage: Vprores_coefficients vectors.bin");
    Decoder dut;
    reset(dut);
    reset_when_coefficient_held(dut);
    for (bool stalled : {false, true}) {
        std::ifstream vectors(argv[1], std::ios::binary);
        require(vectors.good(), "could not open cases");
        std::mt19937 rng(109);
        std::map<unsigned, Counts> counts;
        while (vectors.peek() != EOF) {
            const Trial trial = read_case(vectors);
            replay(dut, trial, stalled, rng, counts[trial.group]);
        }
        for (const auto& [group, result] : counts)
            std::cout << stalled << ' ' << group << ' ' << result.planes << ' ' << result.accepted_words
                      << ' ' << result.coefficients << ' ' << result.cycles << ' '
                      << result.longest_component_cycles << ' ' << result.stalls << '\n';
    }
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
