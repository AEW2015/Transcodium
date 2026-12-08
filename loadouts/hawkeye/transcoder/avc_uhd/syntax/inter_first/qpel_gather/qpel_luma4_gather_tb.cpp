#include "Vqpel_luma4_gather_tb.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <tuple>
#include <utility>
#include <vector>

namespace {
constexpr int width = 3840, height = 2160;
constexpr unsigned sony_handle = 0x3124;
constexpr std::array<int, 6> weights{1, -5, 20, 20, -5, 1};
using Window = std::array<uint8_t, 54>;
using Beat = std::tuple<unsigned, int, int>;

void require(bool pass, const char* reason) {
    if (!pass) throw std::runtime_error(reason);
}

struct Request {
    unsigned handle;
    int x, y;
    unsigned fx, fy;
    uint32_t pixels = 0;
    bool fault = false;
};

struct Observation {
    unsigned groups = 0, bytes = 0, beats = 0, cycles = 0, faults = 0, peak_consecutive = 0;
};

int half(const Window& window, int lane, int fx, int fy) {
    const bool filter_x = fx == 1;
    const bool filter_y = fy == 1;
    const int x0 = lane + (filter_x ? 0 : 2 + (fx == 2));
    const int y0 = filter_y ? 0 : 2 + (fy == 2);
    int total = 0;
    for (int row = 0; row < (filter_y ? 6 : 1); ++row)
        for (int column = 0; column < (filter_x ? 6 : 1); ++column)
            total += (filter_x ? weights[column] : 1) * (filter_y ? weights[row] : 1) *
                     window[(y0 + row) * 9 + x0 + column];
    if (filter_x && filter_y) total = (total + 512) >> 10;
    else if (filter_x || filter_y) total = (total + 16) >> 5;
    return std::clamp(total, 0, 255);
}

uint32_t predict(const Window& window, unsigned fx, unsigned fy) {
    uint32_t result = 0;
    for (unsigned lane = 0; lane < 4; ++lane) {
        int sample;
        if ((fx & 1) && (fy & 1)) {
            sample = (half(window, lane, 1, fy & 2) + half(window, lane, fx & 2, 1) + 1) / 2;
        } else {
            sample = half(window, lane, fx / 2, fy / 2);
            if ((fx | fy) & 1)
                sample = (sample + half(window, lane, (fx + 1) / 2, (fy + 1) / 2) + 1) / 2;
        }
        result |= uint32_t(sample) << (8 * lane);
    }
    return result;
}

class Simulation {
    Vqpel_luma4_gather_tb dut;
    const std::vector<uint8_t>& luma;
    const unsigned gap;
    uint8_t salt = 0;

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

    uint8_t sample(unsigned handle, int x, int y) const {
        return luma[y * width + x] ^ (handle == sony_handle ? salt : 0xa5);
    }

    Window taps(const Request& request) const {
        Window result{};
        for (int row = 0; row < 6; ++row)
            for (int column = 0; column < 9; ++column)
                result[row * 9 + column] = sample(request.handle,
                    std::clamp(request.x + column - 2, 0, width - 1),
                    std::clamp(request.y + row - 2, 0, height - 1));
        return result;
    }

public:
    Simulation(const std::vector<uint8_t>& frame, unsigned configured_gap) : luma(frame), gap(configured_gap) {
        dut.reset = 1;
        dut.invalidate_valid = dut.request_valid = dut.fetch_ready = dut.fetch_response_valid = 0;
        dut.observe_ready = dut.out_ready = 0;
        tick();
        dut.reset = 0;
        dut.eval();
    }

    Request directed(int x, int y, unsigned fx, unsigned fy, unsigned handle = sony_handle) const {
        Request request{handle, x, y, fx, fy};
        request.pixels = predict(taps(request), fx, fy);
        return request;
    }

    void change_surface(uint8_t value) { salt = value; }

    Observation run(const std::vector<Request>& requests, bool invalidate_after_accept = false) {
        struct Flight {
            Beat key;
            unsigned due;
            bool fault;
        };
        std::optional<Flight> flight;
        std::optional<Beat> held_fetch;
        std::deque<Request> queued;
        std::deque<uint32_t> predicted;
        Observation result;
        unsigned sent = 0, received = 0, consecutive = 0;
        bool held_request = false;
        bool await_invalidate = invalidate_after_accept;
        for (unsigned cycle = 0; received < requests.size() || !predicted.empty() || await_invalidate; ++cycle) {
            require(cycle < 180 * (requests.size() + 1), "packed window replay timed out");
            dut.invalidate_valid = await_invalidate && sent == requests.size();
            dut.request_valid = sent < requests.size() && (held_request || !gap || cycle % 13 != 5);
            if (dut.request_valid) {
                const auto& r = requests[sent];
                dut.request_handle = r.handle;
                dut.request_x = r.x;
                dut.request_y = r.y;
                dut.request_fraction_x = r.fx;
                dut.request_fraction_y = r.fy;
            }
            dut.observe_ready = !gap || cycle % 17 >= 4;
            dut.out_ready = !gap || cycle % 19 >= 5;
            dut.fetch_ready = !gap || cycle % 5 >= 2;
            dut.fetch_response_valid = flight && cycle >= flight->due;
            dut.fetch_response_error = dut.fetch_response_valid && flight->fault;
            if (dut.fetch_response_valid) {
                const auto [handle, x, y] = flight->key;
                for (int word = 0; word < 8; ++word) {
                    uint32_t value = 0;
                    for (int i = 0; i < 4; ++i)
                        value |= uint32_t(sample(handle, x + 4 * word + i, y)) << (8 * i);
                    dut.fetch_response_data[word] = value;
                }
            }
            dut.eval();

            if (dut.out_valid) {
                require(!predicted.empty() && dut.pixels == predicted.front(), "four-lane prediction pixel mismatch");
                if (dut.out_ready) {
                    predicted.pop_front();
                    ++result.groups;
                    result.bytes += 4;
                }
            }

            if (dut.window_valid) {
                require(!queued.empty(), "window published without an accepted anchor");
                const auto& request = queued.front();
                require(dut.window_fraction_x == request.fx && dut.window_fraction_y == request.fy &&
                        bool(dut.window_error) == request.fault, "window fraction or error status differs");
                if (!dut.window_error) {
                    const auto reference = taps(request);
                    for (unsigned i = 0; i < reference.size(); ++i) {
                        const auto actual = uint8_t(dut.window[i / 4] >> (8 * (i % 4)));
                        require(actual == reference[i], "aligned rows differ from clamped reference window");
                    }
                }
                if (dut.window_ready) {
                    if (dut.window_error) ++result.faults;
                    else predicted.push_back(request.pixels);
                    queued.pop_front();
                    ++received;
                }
            }
            consecutive = dut.window_valid && dut.window_ready ? consecutive + 1 : 0;
            result.peak_consecutive = std::max(result.peak_consecutive, consecutive);

            const Beat key{dut.fetch_handle, dut.fetch_x, dut.fetch_y};
            if (held_fetch) require(dut.fetch_valid && key == *held_fetch, "stalled wide request changed");
            held_fetch = dut.fetch_valid && !dut.fetch_ready ? std::optional<Beat>(key) : std::nullopt;
            if (dut.fetch_valid && dut.fetch_ready) {
                require(!flight && !queued.empty(), "unexpected wide request or multiple outstanding beats");
                const auto& request = queued.front();
                const auto [handle, x, y] = key;
                const int left = std::clamp(request.x - 2, 0, width - 1) & ~31;
                const int right = std::clamp(request.x + 6, 0, width - 1) & ~31;
                require(handle == request.handle && (x == left || x == right) &&
                        y >= std::clamp(request.y - 2, 0, height - 1) && y <= std::clamp(request.y + 3, 0, height - 1),
                        "wrong handle or unclamped/ref-alignment row address");
                flight = Flight{key, cycle + 1 + (gap ? result.beats % (gap + 1) : 0), request.fault};
                ++result.beats;
            }
            if (dut.fetch_response_valid && dut.fetch_response_ready) flight.reset();
            if (dut.invalidate_valid) {
                require(!dut.request_ready, "request admitted during surface invalidation");
                if (dut.invalidate_ready) {
                    require(queued.empty() && !flight, "surface invalidation discarded a pending reference read");
                    await_invalidate = false;
                }
            }
            held_request = dut.request_valid && !dut.request_ready;
            if (dut.request_valid && dut.request_ready) queued.push_back(requests[sent++]);
            tick();
            ++result.cycles;
        }
        require(sent == requests.size() && queued.empty() && !flight && !dut.window_valid && !dut.out_valid,
                "gather replay left a queued window, wide read or predictor output");
        return result;
    }
};
}

int main(int argc, char** argv) try {
    require(argc == 3, "expected native UHD I420 reference and stock predicted luma vectors");
    std::ifstream input(argv[1], std::ios::binary);
    std::vector<uint8_t> luma(width * height);
    input.read(reinterpret_cast<char*>(luma.data()), luma.size());
    require(bool(input), "reference file omitted UHD luma samples");
    std::ifstream vectors(argv[2]);
    std::vector<Request> native;
    for (Request request{sony_handle, 0, 0, 0, 0};
         vectors >> request.x >> request.y >> request.fx >> request.fy >> std::hex >> request.pixels >> std::dec;)
        native.push_back(request);
    require(vectors.eof() && !native.empty(), "incomplete original quarter-pel vectors");

    for (unsigned gap : {0, 3}) {
        Simulation native_model(luma, gap);
        const auto measured = native_model.run(native);
        require(measured.groups == native.size() && measured.faults == 0, "missing original luma groups");

        Simulation directed(luma, gap);
        std::vector<Request> tests;
        for (const auto [x, y] : {std::pair{-7, -4}, {31, 16}, {32, 17}, {3838, 2159}, {3900, 2220}, {63, 32}})
            for (unsigned fy = 0; fy < 4; ++fy)
                for (unsigned fx = 0; fx < 4; ++fx)
                    tests.push_back(directed.directed(x, y, fx, fy));
        tests.push_back(directed.directed(31, 16, 1, 3, sony_handle + 1));
        const auto hot = directed.directed(31, 16, 1, 3);
        tests.insert(tests.end(), 96, hot);
        const auto directed_result = directed.run(tests, true);
        if (!gap) require(directed_result.peak_consecutive >= 96, "ready row cache missed one group per cycle");
        directed.change_surface(0x5a);
        const auto changed = directed.directed(31, 16, 1, 3);
        const auto replaced = directed.run({changed});
        require(replaced.beats == 12, "invalidation reused stale bytes for a recycled surface handle");

        Simulation fault_model(luma, gap);
        auto fault = fault_model.directed(31, 16, 1, 3);
        fault.fault = true;
        const auto faulty = fault_model.run({fault});
        fault.fault = false;
        const auto retried = fault_model.run({fault});
        require(faulty.faults == 1 && faulty.groups == 0 && faulty.beats == 1 && retried.beats == 12 &&
                retried.groups == 1, "wrong wide fetch fault propagation or retry");
        std::cout << gap << ' ' << measured.groups << ' ' << measured.bytes << ' ' << measured.beats << ' '
                  << measured.cycles << ' ' << measured.peak_consecutive << ' ' << directed_result.groups << ' '
                  << directed_result.peak_consecutive << ' ' << replaced.beats << ' ' << retried.beats << '\n';
    }
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
