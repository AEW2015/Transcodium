#include "Vavc_p_packed_cached_predictor.h"

#include <algorithm>
#include <cstdint>
#include <deque>
#include <iostream>
#include <stdexcept>

namespace {
constexpr uint64_t base = UINT64_C(0x130000000);
constexpr unsigned frame_bytes = 12441600, handle = 0x3124;

void check(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

struct Test {
    struct Read { unsigned due; bool error; };
    struct Accepted { bool start, reference, prediction, last, failed; uint32_t pixels; };
    Vavc_p_packed_cached_predictor dut;
    std::deque<Read> pending;
    unsigned cycle = 0, reads = 0, returns = 0, peak = 0;
    unsigned held_configuration = 0, request_stalls = 0, response_waits = 0, reads_behind_error = 0;
    unsigned pixel = 37, matched = 0;
    bool fail_next_read = false, bank_held = false;
    uint64_t held_address = 0;

    Test() {
        dut.clk = 0;
        dut.reset = 1;
        dut.start_valid = dut.reference_valid = dut.bank_rvalid = 0;
        dut.bank_arready = dut.out_ready = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
        dut.reset = 0;
    }

    Accepted step() {
        ++cycle;
        check(cycle < 40000, "cached predictor did not retire");
        dut.clk = 0;
        dut.bank_arready = cycle % 7 >= 2;
        dut.out_ready = cycle % 11 >= 4;
        dut.bank_rvalid = !pending.empty() && pending.front().due <= cycle;
        dut.bank_rresp = dut.bank_rvalid && pending.front().error ? 2 : 0;
        dut.bank_rlast = 1;
        for (unsigned word = 0; word < 8; ++word) dut.bank_rdata[word] = pixel * 0x01010101u;
        dut.eval();
        check(!dut.bank_protocol_error, "valid ordered Bank A link raised a protocol fault");
        if (bank_held) check(dut.bank_arvalid && dut.bank_araddr == held_address, "stalled Bank A request changed");
        bank_held = dut.bank_arvalid && !dut.bank_arready;
        if (bank_held) {
            held_address = dut.bank_araddr;
            ++request_stalls;
        }
        if (!pending.empty() && !dut.bank_rvalid) ++response_waits;
        if (dut.bank_rvalid && dut.bank_rready) {
            if (pending.front().error) reads_behind_error = pending.size() - 1;
            ++returns;
            pending.pop_front();
        }
        if (dut.bank_arvalid && dut.bank_arready) {
            check(dut.bank_araddr >= base && dut.bank_araddr - base < frame_bytes &&
                  !(dut.bank_araddr & 31), "reference address is outside the selected planar slot");
            pending.push_back({cycle + 17 + cycle % 5, fail_next_read});
            fail_next_read = false;
            ++reads;
            peak = std::max(peak, unsigned(pending.size()));
        }
        const Accepted accepted{bool(dut.start_valid && dut.start_ready), bool(dut.reference_valid && dut.reference_ready),
                                bool(dut.out_valid && dut.out_ready), bool(dut.out_last), bool(dut.out_error),
                                dut.out_pixels};
        if (dut.reference_valid && !dut.reference_ready) ++held_configuration;
        dut.clk = 1;
        dut.eval();
        return accepted;
    }

    void configure(unsigned generation) {
        dut.reference_handle = handle;
        dut.reference_base = base;
        dut.reference_generation = generation;
        dut.reference_valid = 1;
        while (!step().reference) {}
        dut.reference_valid = 0;
    }

    enum class Outcome { pixels, stale, bank_error };

    void predict(unsigned generation, Outcome outcome, unsigned queued_generation = 0) {
        const unsigned before_reads = reads;
        dut.start_valid = 1;
        dut.start_handle = handle;
        dut.start_generation = generation;
        dut.origin_x = 32;
        dut.origin_y = 32;
        dut.partition_shape = 0;
        const uint64_t horizontal = outcome == Outcome::bank_error ? UINT64_C(0xffffffffffffffff) : 0;
        const uint64_t vertical = outcome == Outcome::bank_error ? UINT64_C(0x0001000100010001) : 0;
        dut.motion_x_qpel = horizontal;
        dut.motion_y_qpel = vertical;
        while (!step().start) {}
        dut.start_valid = 0;
        bool begun_update = false;
        unsigned groups = 0, errors = 0;
        while (true) {
            if (queued_generation && !begun_update && reads > before_reads) {
                dut.reference_valid = 1;
                dut.reference_generation = queued_generation;
                begun_update = true;
            }
            const auto accepted = step();
            check(!accepted.reference, "new generation was accepted before the active prediction retired");
            if (!accepted.prediction) continue;
            if (accepted.failed) {
                ++errors;
                check(accepted.last && accepted.pixels == 0, "prediction failure exposed partial samples");
            } else {
                ++groups;
                check(accepted.pixels == pixel * 0x01010101u, "prediction observed a stale or corrupted reference");
            }
            if (accepted.last) break;
        }
        check(pending.empty() && reads == returns, "prediction retired before draining outstanding physical reads");
        if (outcome == Outcome::pixels) {
            check(errors == 0 && groups == 96, "cached predictor did not return one whole 4:2:0 block");
            matched += groups * 4;
        } else {
            check(groups == 0 && errors == 1, "bad reference did not yield one terminal error");
            if (outcome == Outcome::stale) check(reads == before_reads, "stale reference escaped to Bank A");
            else check(reads > before_reads, "bank error test completed without a physical read");
        }
        if (queued_generation) {
            check(begun_update, "no active-read generation transition was exercised");
            while (!step().reference) {}
            dut.reference_valid = 0;
        }
    }
};
}

int main() try {
    Test test;
    test.configure(42);
    test.predict(42, Test::Outcome::pixels);
    const auto cold = test.reads;
    check(cold != 0, "first prediction did not fetch the original surface slot");
    test.configure(42);
    test.predict(42, Test::Outcome::pixels);
    check(test.reads - cold < cold, "same generation discarded the reusable prediction lines");

    test.configure(43);
    test.pixel = 91;
    test.predict(42, Test::Outcome::stale);
    const auto before_replace = test.reads;
    test.predict(43, Test::Outcome::pixels, 44);
    check(test.reads > before_replace, "changed generation retained stale inner predictor windows");

    test.pixel = 117;
    test.fail_next_read = true;
    test.predict(44, Test::Outcome::bank_error);
    test.predict(44, Test::Outcome::pixels);
    check(test.peak >= 2 && test.held_configuration && test.request_stalls && test.response_waits && test.reads_behind_error,
          "directed tests missed concurrent physical reads, generation drain or link backpressure");
    std::cout << test.matched << ' ' << test.reads << ' ' << test.returns << ' ' << test.peak << ' '
              << test.held_configuration << ' ' << test.request_stalls << ' ' << test.response_waits << ' '
              << test.reads_behind_error << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
