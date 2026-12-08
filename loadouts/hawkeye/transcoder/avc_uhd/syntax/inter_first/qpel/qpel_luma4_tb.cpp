#include "Vavc_uhd_qpel_luma4.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <random>
#include <stdexcept>
#include <vector>

namespace {
using Window = std::array<uint8_t, 54>;

struct Request {
    Window window;
    unsigned fx, fy;
    uint32_t expected;
};

constexpr std::array<int, 6> weights{1, -5, 20, 20, -5, 1};

int half_sample(const Window &window, int x, int hx, int hy) {
    const bool filter_x = hx == 1;
    const bool filter_y = hy == 1;
    const int x_base = filter_x ? x : x + 2 + (hx == 2);
    const int y_base = filter_y ? 0 : 2 + (hy == 2);
    int sum = 0;
    for (int row = 0; row < (filter_y ? 6 : 1); ++row)
        for (int column = 0; column < (filter_x ? 6 : 1); ++column)
            sum += (filter_x ? weights[column] : 1) * (filter_y ? weights[row] : 1) *
                   window[(y_base + row) * 9 + x_base + column];
    if (filter_x && filter_y) sum = (sum + 512) >> 10;
    else if (filter_x || filter_y) sum = (sum + 16) >> 5;
    return std::clamp(sum, 0, 255);
}

uint32_t expected_pixels(const Window &window, unsigned fx, unsigned fy) {
    uint32_t result = 0;
    for (int lane = 0; lane < 4; ++lane) {
        int sample;
        if ((fx & 1) && (fy & 1)) {
            const int horizontal = half_sample(window, lane, 1, fy & 2);
            const int vertical = half_sample(window, lane, fx & 2, 1);
            sample = (horizontal + vertical + 1) / 2;
        } else {
            sample = half_sample(window, lane, fx / 2, fy / 2);
            if ((fx | fy) & 1)
                sample = (sample + half_sample(window, lane, (fx + 1) / 2, (fy + 1) / 2) + 1) / 2;
        }
        result |= uint32_t(sample) << (8 * lane);
    }
    return result;
}

void tick(Vavc_uhd_qpel_luma4 &dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void drive(Vavc_uhd_qpel_luma4 &dut, const Request &request) {
    dut.fraction_x = request.fx;
    dut.fraction_y = request.fy;
    for (unsigned word = 0; word < 14; ++word) dut.window[word] = 0;
    for (unsigned byte = 0; byte < request.window.size(); ++byte)
        dut.window[byte / 4] |= uint32_t(request.window[byte]) << (byte % 4 * 8);
}

unsigned check(Vavc_uhd_qpel_luma4 &dut, const std::vector<Request> &requests, bool stall) {
    dut.reset = 1;
    dut.in_valid = 0;
    dut.out_ready = 0;
    tick(dut);
    dut.reset = 0;
    std::deque<uint32_t> expected;
    unsigned cycles = 0, submitted = 0, completed = 0;
    bool held_valid = false;
    while (completed < requests.size()) {
        dut.in_valid = submitted < requests.size() && (held_valid || !stall || cycles % 19 != 3);
        dut.out_ready = !stall || cycles % 13 >= 4;
        if (dut.in_valid) drive(dut, requests[submitted]);
        dut.eval();
        if (dut.out_valid) {
            if (expected.empty() || dut.pixels != expected.front())
                throw std::runtime_error("quarter-pel luma result differs from the tap-by-tap reference");
            if (dut.out_ready) {
                expected.pop_front();
                ++completed;
            }
        }
        held_valid = dut.in_valid && !dut.in_ready;
        if (dut.in_valid && dut.in_ready) expected.push_back(requests[submitted++].expected);
        tick(dut);
        if (++cycles > 3 * requests.size() + 32) throw std::runtime_error("luma pipeline stopped");
    }
    if (submitted != requests.size() || !expected.empty() || dut.out_valid)
        throw std::runtime_error("luma pipeline dropped or duplicated output");
    return cycles;
}
}

int main() try {
    std::vector<Request> requests;
    std::mt19937 rng(0x79041947);
    for (unsigned pattern = 0; pattern < 2048; ++pattern) {
        Window window{};
        for (unsigned i = 0; i < window.size(); ++i) {
            if (pattern < 2) window[i] = pattern ? 255 : 0;
            else if (pattern < 56) window[i] = (i == pattern - 2) ? 255 : 0;
            else if (pattern < 110) window[i] = (i == pattern - 56) ? 0 : 255;
            else if (pattern < 126) window[i] = (rng() & 1) ? 0 : 255;
            else window[i] = rng() & 255;
        }
        for (unsigned fy = 0; fy < 4; ++fy)
            for (unsigned fx = 0; fx < 4; ++fx)
                requests.push_back({window, fx, fy, expected_pixels(window, fx, fy)});
    }
    Vavc_uhd_qpel_luma4 dut;
    const auto no_stalls = check(dut, requests, false);
    const auto stalls = check(dut, requests, true);
    if (no_stalls != requests.size() + 2) throw std::runtime_error("luma pipeline missed its one-group-per-cycle rate");
    std::cout << "QPEL_LUMA4_PASS groups=" << requests.size() << " samples_per_schedule=" << requests.size() * 4
              << " unstalled_cycles=" << no_stalls << " stalled_cycles=" << stalls << '\n';
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
