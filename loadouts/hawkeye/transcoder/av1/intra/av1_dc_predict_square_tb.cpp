#include "Vav1_dc_predict_square.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <iostream>
#include <random>
#include <stdexcept>
#include <vector>

using Predictor = void (*)(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);

extern "C" {
void aom_dc_128_predictor_16x16_c(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);
void aom_dc_left_predictor_16x16_c(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);
void aom_dc_top_predictor_16x16_c(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);
void aom_dc_predictor_16x16_c(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);
void aom_dc_128_predictor_32x32_c(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);
void aom_dc_left_predictor_32x32_c(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);
void aom_dc_top_predictor_32x32_c(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);
void aom_dc_predictor_32x32_c(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);
}

static constexpr unsigned size = DC_SIZE;
using Edge = std::array<uint8_t, size>;

struct Edges {
    Edge top, left;
    unsigned flags;
};

static void require(bool condition, const char* reason) {
    if (!condition) throw std::runtime_error(reason);
}

static uint8_t libaom(const Edges& input) {
    const bool have_top = (input.flags & 1) && !(input.flags & 4);
    const bool have_left = (input.flags & 2) && !(input.flags & 8);
    constexpr std::array<Predictor, 4> predictors16{
        aom_dc_128_predictor_16x16_c, aom_dc_left_predictor_16x16_c,
        aom_dc_top_predictor_16x16_c, aom_dc_predictor_16x16_c};
    constexpr std::array<Predictor, 4> predictors32{
        aom_dc_128_predictor_32x32_c, aom_dc_left_predictor_32x32_c,
        aom_dc_top_predictor_32x32_c, aom_dc_predictor_32x32_c};
    const auto& predictors = size == 16 ? predictors16 : predictors32;
    std::array<uint8_t, size * size> output{};
    predictors[2 * have_top + have_left](output.data(), size, input.top.data(), input.left.data());
    require(std::all_of(output.begin(), output.end(), [&](uint8_t pixel) { return pixel == output[0]; }),
            "libaom DC predictor was not scalar");
    return output[0];
}

static std::vector<Edges> vectors() {
    std::vector<Edges> result;
    for (unsigned flags = 0; flags < 16; ++flags) {
        Edges input{{}, {}, flags};
        input.left.fill(255);
        result.push_back(input);
        std::swap(input.top, input.left);
        result.push_back(input);
        input.top.fill(255);
        input.left.fill(255);
        result.push_back(input);
        for (int delta : {-1, 0, 1}) {
            // Edge sums one step below, exactly at, and above the half tie.
            input.top.fill(73);
            input.left.fill(73);
            input.top.front() += size / 2;
            input.left.back() += int(size / 2) + delta;
            result.push_back(input);
            std::swap(input.top, input.left);
            result.push_back(input);
        }
    }
    std::mt19937 rng(512667);
    for (unsigned i = 0; i < 8192; ++i) {
        Edges input{{}, {}, i & 15};
        for (unsigned j = 0; j < size; ++j) {
            input.top[j] = uint8_t(rng());
            input.left[j] = uint8_t(rng());
        }
        result.push_back(input);
    }
    return result;
}

static void tick(Vav1_dc_predict_square& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static uint32_t word(const Edge& edge, unsigned start) {
    uint32_t value = 0;
    for (unsigned lane = 0; lane < 4; ++lane) value |= uint32_t(edge[start + lane]) << (8 * lane);
    return value;
}

static void drive(Vav1_dc_predict_square& dut, const Edges& input) {
    dut.top_available = (input.flags & 1) != 0;
    dut.left_available = (input.flags & 2) != 0;
    dut.tile_top = (input.flags & 4) != 0;
    dut.tile_left = (input.flags & 8) != 0;
    for (unsigned index = 0; index < size / 4; ++index) {
        dut.top_border[index] = word(input.top, index * 4);
        dut.left_border[index] = word(input.left, index * 4);
    }
}

static void replay(const std::vector<Edges>& input, bool random_stalls) {
    Vav1_dc_predict_square dut;
    dut.clk = 0;
    dut.rst = 1;
    dut.eval();
    tick(dut);
    dut.rst = 0;

    // Fill both slots, hold the output, and verify that synchronous reset flushes them.
    drive(dut, input.front());
    dut.req_valid = 1;
    dut.dc_ready = 0;
    tick(dut);
    tick(dut);
    require(dut.dc_valid && !dut.req_ready, "DC predictor slots did not fill under backpressure");
    dut.rst = 1;
    tick(dut);
    require(!dut.dc_valid, "reset leaked a pending DC response");
    dut.rst = 0;

    std::deque<uint8_t> expected;
    std::mt19937 rng(112894);
    size_t next = 0, completed = 0, overlap = 0, holds = 0, cycles = 0;
    bool request_held = false, result_held = false;
    while (completed < input.size()) {
        require(++cycles < input.size() * 32, "DC predictor replay timed out");
        if (next < input.size() && (!random_stalls || rng() % 5 != 0)) request_held = true;
        dut.req_valid = request_held;
        if (request_held) drive(dut, input[next]);
        dut.dc_ready = !random_stalls || rng() % 3 != 0;
        dut.eval();
        require(!result_held || dut.dc_valid, "DC predictor dropped a stalled result");
        result_held = dut.dc_valid && !dut.dc_ready;
        holds += result_held;
        if (dut.dc_valid) {
            require(!expected.empty() && dut.dc_value == expected.front(), "DC predictor value differs from libaom");
            if (dut.dc_ready) {
                ++completed;
                expected.pop_front();
            }
        }
        if (dut.req_valid && dut.req_ready) {
            overlap += dut.dc_valid && dut.dc_ready;
            expected.push_back(libaom(input[next++]));
            request_held = false;
        }
        tick(dut);
    }
    require(expected.empty() && next == completed, "DC predictor left requests pending");
    require(random_stalls ? holds > 0 && overlap > 0 : cycles == input.size() + 2,
            "missing output-stall coverage or unexpected steady-state throughput");
    std::cout << "dc_size=" << size << " requests=" << completed << " cycles=" << cycles
              << " result_stalls=" << holds << " simultaneous=" << overlap << '\n';
}

int main() try {
    const auto input = vectors();
    replay(input, false);
    replay(input, true);
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
