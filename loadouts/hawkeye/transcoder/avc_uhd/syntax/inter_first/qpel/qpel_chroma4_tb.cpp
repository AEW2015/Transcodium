#include "Vavc_uhd_qpel_chroma4.h"

#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using Window = std::array<uint8_t, 10>;

struct Request {
    Window window;
    unsigned fx, fy;
    uint32_t expected;
};

uint32_t direct_bilinear(const Window &window, unsigned fx, unsigned fy) {
    uint32_t result = 0;
    for (unsigned lane = 0; lane < 4; ++lane) {
        const unsigned total = (8 - fx) * (8 - fy) * window[lane] +
                               fx * (8 - fy) * window[lane + 1] +
                               (8 - fx) * fy * window[5 + lane] +
                               fx * fy * window[6 + lane];
        result |= ((total + 32) / 64) << (lane * 8);
    }
    return result;
}

void tick(Vavc_uhd_qpel_chroma4 &dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void drive(Vavc_uhd_qpel_chroma4 &dut, const Request &request) {
    dut.fraction_x = request.fx;
    dut.fraction_y = request.fy;
    for (unsigned word = 0; word < 3; ++word) dut.window[word] = 0;
    for (unsigned byte = 0; byte < request.window.size(); ++byte)
        dut.window[byte / 4] |= uint32_t(request.window[byte]) << (byte % 4 * 8);
}

unsigned check(Vavc_uhd_qpel_chroma4 &dut, const std::vector<Request> &requests, bool stalled) {
    dut.reset = 1;
    dut.in_valid = 0;
    dut.out_ready = 0;
    tick(dut);
    dut.reset = 0;
    std::deque<uint32_t> expected;
    unsigned cycles = 0, submitted = 0, completed = 0;
    bool held = false;
    while (completed < requests.size()) {
        dut.in_valid = submitted < requests.size() && (held || !stalled || cycles % 19 != 3);
        dut.out_ready = !stalled || cycles % 13 >= 4;
        if (dut.in_valid) drive(dut, requests[submitted]);
        dut.eval();
        if (dut.out_valid) {
            if (expected.empty() || dut.pixels != expected.front())
                throw std::runtime_error("packed chroma differs from the reference prediction");
            if (dut.out_ready) {
                expected.pop_front();
                ++completed;
            }
        }
        held = dut.in_valid && !dut.in_ready;
        if (dut.in_valid && dut.in_ready) expected.push_back(requests[submitted++].expected);
        tick(dut);
        if (++cycles > 3 * requests.size() + 32) throw std::runtime_error("chroma pipeline stopped");
    }
    if (submitted != requests.size() || !expected.empty() || dut.out_valid)
        throw std::runtime_error("chroma pipeline dropped or duplicated output");
    return cycles;
}

std::vector<Request> stock_requests(const char *path) {
    std::ifstream input(path);
    if (!input) throw std::runtime_error("cannot open the stock predictor vectors");
    std::vector<Request> requests;
    unsigned fx, fy;
    std::string window_text, expected_text;
    while (input >> fx) {
        if (!(input >> fy >> window_text >> expected_text))
            throw std::runtime_error("incomplete chroma stimulus record");
        Request request{{}, fx, fy, 0};
        if (fx > 7 || fy > 7 || window_text.size() != 20 || expected_text.size() != 8)
            throw std::runtime_error("invalid chroma stimulus record");
        for (unsigned byte = 0; byte < request.window.size(); ++byte)
            request.window[byte] = std::stoul(window_text.substr(byte * 2, 2), nullptr, 16);
        request.expected = std::stoul(expected_text, nullptr, 16);
        if (direct_bilinear(request.window, fx, fy) != request.expected)
            throw std::runtime_error("scalar bilinear computation differs from stock Sony prediction");
        requests.push_back(request);
    }
    if (requests.empty() || !input.eof()) throw std::runtime_error("stock vectors are missing or incomplete");
    return requests;
}
}

int main(int argc, char **argv) try {
    if (argc != 2) throw std::runtime_error("expected a stock Sony chroma stimulus file");
    std::vector<Request> directed;
    std::mt19937 rng(0x41434852);
    for (unsigned pattern = 0; pattern < 1024; ++pattern) {
        Window window{};
        for (unsigned byte = 0; byte < window.size(); ++byte) {
            if (pattern < 2) window[byte] = pattern ? 255 : 0;
            else if (pattern < 12) window[byte] = byte == pattern - 2 ? 255 : 0;
            else if (pattern < 22) window[byte] = byte == pattern - 12 ? 0 : 255;
            else if (pattern < 38) window[byte] = (rng() & 1) ? 0 : 255;
            else window[byte] = rng() & 255;
        }
        for (unsigned fy = 0; fy < 8; ++fy)
            for (unsigned fx = 0; fx < 8; ++fx)
                directed.push_back({window, fx, fy, direct_bilinear(window, fx, fy)});
    }
    const auto stock = stock_requests(argv[1]);
    Vavc_uhd_qpel_chroma4 dut;
    for (const auto *requests : std::array<const std::vector<Request> *, 2>{&directed, &stock}) {
        const unsigned unstalled = check(dut, *requests, false);
        const unsigned stalled = check(dut, *requests, true);
        if (unstalled != requests->size() + 2)
            throw std::runtime_error("chroma pipeline missed the one-group-per-cycle rate");
        std::cout << requests->size() << ' ' << unstalled << ' ' << stalled << '\n';
    }
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
