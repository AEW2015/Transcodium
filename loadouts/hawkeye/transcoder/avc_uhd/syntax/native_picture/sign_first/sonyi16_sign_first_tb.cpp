#include "Vsonyi16_sign_first_tb.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <random>
#include <stdexcept>
#include <vector>

namespace {
struct Bin { unsigned mode, context, coefficient; bool value, sign, fault; };
struct Stats {
    uint64_t cycles = 0, commands = 0, results = 0, faults = 0, resets = 0;
    uint64_t direct = 0, delayed = 0, handoff_cycles = 0, request_holds = 0, output_holds = 0;
};

void check(bool valid, const char* reason) {
    if (!valid) throw std::runtime_error(reason);
}

void tick(Vsonyi16_sign_first_tb& dut) {
    dut.clk = 0;
    dut.eval();
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void reset(Vsonyi16_sign_first_tb& dut) {
    dut.rst = 1;
    dut.in_valid = dut.bin_req_ready = dut.bin_rsp_valid = dut.out_ready = dut.next_valid = 0;
    tick(dut);
    dut.rst = 0;
    dut.eval();
    check(dut.in_ready && !dut.out_valid && !dut.bin_req_valid && !dut.bin_rsp_ready, "reset leaked stale handshake");
}

std::vector<Bin> bins_for(const std::vector<int>& values, unsigned base, unsigned eq1 = 0, unsigned gt1 = 0) {
    std::vector<Bin> expected;
    for (unsigned coefficient = 0; coefficient < values.size(); ++coefficient) {
        const int level = values[coefficient];
        const auto magnitude = static_cast<unsigned>(std::abs(level));
        auto append = [&](unsigned mode, unsigned context, bool value, bool sign = false) {
            expected.push_back({mode, context, coefficient, value, sign, false});
        };
        append(0, gt1 ? base : base + std::min(4u, 1 + eq1), magnitude > 1);
        if (magnitude > 1) {
            const auto unary = base + 5 + std::min(4u, gt1);
            for (unsigned n = 2; n < std::min(magnitude, 15u); ++n) append(0, unary, true);
            if (magnitude < 15) {
                append(0, unary, false);
            } else {
                const unsigned escape = magnitude - 14;
                unsigned prefix = 0;
                for (unsigned n = escape; n > 1; n >>= 1) ++prefix;
                for (unsigned n = 0; n < std::min(prefix, 15u); ++n) append(1, 0, true);
                if (prefix >= 15) break;
                append(1, 0, false);
                for (unsigned bit = prefix; bit > 0; --bit) append(1, 0, bool(escape & (1u << (bit - 1))));
            }
        }
        append(1, 0, level < 0, true);
        if (level > 32767 || level < -32768) break;
        eq1 += magnitude == 1;
        gt1 += magnitude > 1;
    }
    return expected;
}

using Result = std::array<int, 3>;

Result result(const Vsonyi16_sign_first_tb& dut) {
    return {dut.out_tag, dut.out_error, static_cast<int16_t>(dut.out_level)};
}

void replay(Vsonyi16_sign_first_tb& dut, const std::vector<int>& levels, unsigned seed, bool stalls, Stats& stats,
            unsigned eq1 = 0, unsigned gt1 = 0, int inject = -1, unsigned reset_test = 0) {
    const bool baseline = dut.variant >= 2;
    const unsigned max_previous = dut.variant % 2 ? 14 : 15;
    auto bins = bins_for(levels, dut.variant % 2 ? 237 : 227, eq1, gt1);
    unsigned outputs = levels.size();
    bool fault = eq1 + gt1 > max_previous;
    if (fault) {
        outputs = 1;
        bins.clear();
    } else if (inject >= 0) {
        check(static_cast<unsigned>(inject) < bins.size(), "invalid fault vector");
        bins[inject].fault = fault = true;
        outputs = bins[inject].coefficient + 1;
        bins.resize(inject + 1);
    } else {
        for (unsigned position = 0; position < levels.size(); ++position) {
            if (levels[position] > 32767 || levels[position] < -32768) {
                outputs = position + 1;
                fault = true;
                break;
            }
        }
    }

    unsigned sent = 0, received = 0, output = 0, inputs = 0, due = 0, cycle = 0;
    int handoff = -1;
    bool held_req = false, held_output = false;
    unsigned held_mode = 0, held_context = 0;
    Result held_result{};
    for (; output < outputs && cycle < 8192; ++cycle) {
        const bool pending = received < sent;
        const Bin reply = pending ? bins[received] : Bin{};
        dut.in_valid = inputs == output && (baseline || inputs == 0);
        dut.in_tag = seed & 255u;
        dut.in_eq1 = eq1;
        dut.in_gt1 = gt1;
        dut.next_valid = output + 1 < levels.size();
        dut.out_ready = reset_test != 1 && (!stalls || (cycle + seed) % 7 >= 3);
        dut.bin_req_ready = (!stalls || (3 * cycle + seed) % 11 >= 4) &&
                            !(reset_test == 2 && pending && reply.sign);
        dut.bin_rsp_valid = pending && cycle >= due;
        dut.bin_rsp_value = reply.value;
        dut.bin_rsp_error = reply.fault;
        dut.eval();

        if (held_req) check(dut.bin_req_valid && dut.bin_req_mode == held_mode && dut.bin_req_context == held_context,
                            "request did not hold exact mode and context under backpressure");
        if (held_output) check(dut.out_valid && result(dut) == held_result, "held signed result changed while blocked");
        held_req = dut.bin_req_valid && !dut.bin_req_ready;
        if (held_req) {
            held_mode = dut.bin_req_mode;
            held_context = dut.bin_req_context;
            ++stats.request_holds;
        }
        held_output = dut.out_valid && !dut.out_ready;
        if (held_output) {
            held_result = result(dut);
            check(baseline || !dut.bin_rsp_ready, "sign consumed before the result had credit");
            ++stats.output_holds;
        }
        if (dut.in_valid && dut.in_ready) ++inputs;
        if (dut.bin_rsp_valid && dut.bin_rsp_ready) {
            if (reply.sign && !reply.fault && reply.coefficient + 1 < outputs) handoff = cycle;
            ++received;
        }
        if (dut.bin_req_valid && dut.bin_req_ready) {
            check(sent == received && sent < bins.size(), "extra bin request or multiple responses outstanding");
            const auto command = bins[sent];
            check(dut.bin_req_mode == command.mode && dut.bin_req_context == command.context,
                  "mode, context or issue order differs from coefficient syntax");
            if (handoff >= 0) {
                const auto elapsed = cycle - static_cast<unsigned>(handoff);
                if (!stalls) check(elapsed == (baseline ? 3u : 0u), "unstalled sign handoff has unexpected latency");
                stats.direct += elapsed == 0;
                stats.delayed += elapsed != 0;
                stats.handoff_cycles += elapsed;
                handoff = -1;
            }
            ++sent;
            due = cycle + 1 + (stalls ? (cycle + seed) % 3 : 0);
        }
        if (dut.out_valid && dut.out_ready) {
            const bool error = fault && output + 1 == outputs;
            const int value = error ? 0 : levels[output];
            check(result(dut) == Result{static_cast<int>(seed & 255u), error, value}, "signed value, fault or tag differs");
            eq1 += std::abs(value) == 1;
            gt1 += std::abs(value) > 1;
            ++output;
        }
        tick(dut);
        if ((reset_test == 1 && held_output) || (reset_test == 2 && output == 1)) {
            check(reset_test != 2 || (held_req && sent == received), "reset case caught no blocked successor");
            reset(dut);
            ++stats.resets;
            return;
        }
    }
    check(output == outputs && sent == bins.size() && received == sent && !reset_test, "incomplete command/result/reset trace");
    check(inputs == (baseline ? outputs : 1u), "wrong number of block starts");
    dut.in_valid = dut.bin_rsp_valid = dut.next_valid = 0;
    dut.bin_req_ready = dut.out_ready = 1;
    dut.eval();
    check(dut.in_ready && !dut.bin_req_valid && !dut.out_valid && !dut.bin_rsp_ready, "stale command or result after block");
    stats.cycles += cycle;
    stats.commands += sent;
    stats.results += output;
    stats.faults += fault;
}
}  // namespace

int main() try {
    Vsonyi16_sign_first_tb dut;
    for (unsigned flavor = 0; flavor < 2; ++flavor) {
        for (unsigned stall = 0; stall < 2; ++stall) {
            Stats reference, candidate;
            std::mt19937 random(51104 + flavor);
            const std::vector<int> choices{1, -1, 2, -2, 3, -7, 14, -15, 16, 411, -1024, 32767, -32768};
            for (unsigned test = 0; test < 192; ++test) {
                const unsigned count = 1 + test % (16 - flavor);
                std::vector<int> levels;
                for (unsigned index = 0; index < count; ++index) levels.push_back(choices[random() % choices.size()]);
                dut.variant = flavor + 2;
                reset(dut);
                replay(dut, levels, test, stall, reference);
                dut.variant = flavor;
                reset(dut);
                replay(dut, levels, test, stall, candidate);
            }
            check(candidate.commands == reference.commands && candidate.results == reference.results, "unmatched trace counts");
            if (!stall) check(candidate.cycles < reference.cycles && !candidate.delayed, "ready handoff failed to overlap");
            if (stall) check(candidate.request_holds && candidate.output_holds && candidate.delayed, "missing stall aperture");
            std::cout << "READY flavor=" << flavor << " stalls=" << stall << " cases=192 commands=" << candidate.commands
                      << " results=" << candidate.results << " candidate_cycles=" << candidate.cycles
                      << " control_cycles=" << reference.cycles << " direct_turnovers=" << candidate.direct
                      << " delayed_turnovers=" << candidate.delayed << " handoff_cycles=" << candidate.handoff_cycles
                      << " control_handoff_cycles=" << reference.handoff_cycles << " request_holds=" << candidate.request_holds
                      << " output_holds=" << candidate.output_holds << '\n';
        }
        Stats faults;
        dut.variant = flavor;
        const std::vector<int> fault_levels{1, -15, -1, 16};
        const auto fault_bins = bins_for(fault_levels, flavor ? 237 : 227);
        for (unsigned index = 0; index < fault_bins.size(); ++index) {
            reset(dut);
            replay(dut, fault_levels, index, true, faults, 0, 0, index);
        }
        for (const auto invalid : {32768, -32782}) {
            reset(dut);
            replay(dut, {invalid, 1}, 50, true, faults);
        }
        reset(dut);
        replay(dut, {1, 2}, 60, true, faults, 16, 0);
        reset(dut);
        replay(dut, {1, 2}, 61, false, faults, 0, 0, -1, 1);
        replay(dut, {1, 2}, 62, false, faults, 0, 0, -1, 2);
        replay(dut, {-2, -1, -32768}, 63, false, faults);
        check(faults.faults == fault_bins.size() + 3 && faults.resets == 2, "fault/reset coverage differs");
        std::cout << "FAULT flavor=" << flavor << " injected_responses=" << fault_bins.size()
                  << " faults=" << faults.faults << " resets=" << faults.resets << " commands=" << faults.commands
                  << " results=" << faults.results << '\n';
    }
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
