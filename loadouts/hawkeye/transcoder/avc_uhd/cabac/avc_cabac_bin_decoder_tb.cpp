#include "Vavc_cabac_bin_decoder.h"

#include <array>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

struct Event {
    char kind;
    int mode = 0, state = 0, mps = 0;
    size_t bits_consumed = 0;
    // Bin, context-valid, context state, context MPS, error, range, offset.
    std::array<int, 7> result{};
};

static void check(bool condition, const char* description, size_t event) {
    if (!condition) throw std::runtime_error(std::to_string(event) + ": " + description);
}

static void tick(Vavc_cabac_bin_decoder& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static std::vector<Event> read_events(std::istream& input) {
    std::vector<Event> events;
    char kind;
    while (input >> kind) {
        Event event{kind};
        auto& result = event.result;
        switch (kind) {
        case 'S': input >> result[4] >> result[5] >> result[6]; break;
        case 'C':
            input >> event.mode >> event.state >> event.mps;
            for (auto& field : result) input >> field;
            break;
        case 'R': break;
        default: throw std::runtime_error("invalid test event");
        }
        if (!(input >> event.bits_consumed)) throw std::runtime_error("truncated test event");
        events.push_back(event);
    }
    return events;
}

static void replay(const std::string& bits, const std::vector<Event>& events, unsigned seed) {
    Vavc_cabac_bin_decoder dut;
    dut.clk = 0;
    std::mt19937 rng(seed);
    const bool no_stalls = seed == 0;
    size_t cycles = 0, sent = 0, completed = 0, consumed = 0;
    size_t input_stalls = 0, output_stalls = 0, simultaneous = 0;
    bool bit_pending = false, event_pending = false, response_held = false;

    while (completed != events.size()) {
        check(++cycles < 64 * events.size(), "replay timed out", completed);
        const Event* event = sent < events.size() ? &events[sent] : nullptr;
        if (event && event->kind == 'R' && sent == completed) {
            check(consumed == event->bits_consumed, "reset bit position differs", completed);
            dut.rst = 1;
            dut.start_valid = 1;
            dut.cmd_valid = 1;
            dut.bit_valid = 1;
            dut.eval();
            check(!dut.start_ready && !dut.cmd_ready && !dut.bit_ready, "reset accepted a transfer", completed);
            tick(dut);
            check(!dut.rsp_valid && !dut.start_done && !dut.start_error, "reset left a result pending", completed);
            dut.rst = 0;
            ++sent;
            ++completed;
            continue;
        }

        if (event && event->kind != 'R') event_pending |= no_stalls || rng() % 5 != 0;
        if (consumed < bits.size()) bit_pending |= no_stalls || rng() % 3 != 0;
        dut.start_valid = event_pending && event && event->kind == 'S';
        dut.cmd_valid = event_pending && event && event->kind == 'C';
        dut.cmd_mode = event ? event->mode : 0;
        dut.cmd_state = event ? event->state : 0;
        dut.cmd_mps = event ? event->mps : 0;
        dut.bit_valid = bit_pending;
        dut.bit_data = bit_pending && bits[consumed] == '1';
        dut.rsp_ready = no_stalls || rng() % 4 != 0;
        dut.eval();

        check(!response_held || dut.rsp_valid, "response valid dropped under backpressure", completed);
        response_held = dut.rsp_valid && !dut.rsp_ready;
        check(!(dut.start_done && dut.rsp_valid), "two completions in one cycle", completed);
        if (dut.start_done || dut.rsp_valid) {
            check(completed < sent, "unsolicited completion", completed);
            const Event& expected = events[completed];
            check(consumed == expected.bits_consumed, "incorrect bit consumption", completed);
            if (dut.start_done) {
                check(expected.kind == 'S' &&
                          std::array<int, 3>{dut.start_error, dut.cod_range, dut.cod_offset} ==
                          std::array<int, 3>{expected.result[4], expected.result[5], expected.result[6]},
                      "incorrect start response", completed);
                ++completed;
            } else {
                std::array<int, 7> actual{dut.rsp_bin, dut.rsp_context_valid, dut.rsp_state, dut.rsp_mps,
                                          dut.rsp_error, dut.cod_range, dut.cod_offset};
                check(expected.kind == 'C' && actual == expected.result, "bin or arithmetic state differs", completed);
                if (dut.rsp_ready) ++completed;
                else ++output_stalls;
            }
        }

        if ((dut.start_valid && dut.start_ready) || (dut.cmd_valid && dut.cmd_ready)) {
            check(sent == completed, "accepted a second operation while the result was blocked", completed);
            simultaneous += dut.rsp_valid && dut.rsp_ready;
            event_pending = false;
            ++sent;
        }
        if (dut.bit_ready) {
            if (dut.bit_valid) {
                ++consumed;
                bit_pending = false;
            } else {
                ++input_stalls;
            }
        }
        tick(dut);
    }

    // Keep offering a bit after all operations to catch an unintended speculative read.
    dut.cmd_valid = 0;
    dut.start_valid = 0;
    dut.bit_valid = 1;
    dut.rsp_ready = 1;
    dut.eval();
    check(consumed + 8 == bits.size() && sent == completed, "unretired events or extra input bits", completed);
    check(!dut.bit_ready && !dut.rsp_valid && !dut.start_done, "activity after final completion", completed);
    check(simultaneous > 0, "no same-cycle completion and request coverage", completed);
    if (!no_stalls) check(input_stalls > 0 && output_stalls > 0, "missing backpressure coverage", completed);
    std::cout << "seed=" << seed << " cycles=" << cycles << " input_bits=" << consumed
              << " input_stalls=" << input_stalls << " response_stalls=" << output_stalls
              << " simultaneous=" << simultaneous << '\n';
}

int main(int argc, char** argv) try {
    if (argc != 3) throw std::runtime_error("usage: model vectors.txt stall-seed");
    std::ifstream input(argv[1]);
    std::string bits;
    if (!(input >> bits)) throw std::runtime_error("empty vector file");
    replay(bits, read_events(input), std::stoul(argv[2]));
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
