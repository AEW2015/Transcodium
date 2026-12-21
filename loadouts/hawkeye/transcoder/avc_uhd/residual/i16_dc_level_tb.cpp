#include "Vavc_cabac_i16_dc_level.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {
struct Bin { unsigned mode, context; bool value; };
using Result = std::array<int64_t, 3>;

void check(bool good, const char* message) {
    if (!good) throw std::runtime_error(message);
}

void tick(Vavc_cabac_i16_dc_level& dut) {
    dut.clk = 0;
    dut.eval();
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void reset(Vavc_cabac_i16_dc_level& dut) {
    dut.rst = 1;
    dut.in_valid = dut.bin_req_ready = dut.bin_rsp_valid = dut.out_ready = 0;
    tick(dut);
    dut.rst = 0;
    dut.eval();
    check(dut.in_ready && !dut.out_valid && !dut.bin_req_valid && !dut.bin_rsp_ready, "reset did not clear the level lane");
}

std::vector<Bin> encoded_level(unsigned magnitude, bool negative, unsigned eq1, unsigned gt1) {
    if (eq1 + gt1 > 15) return {};
    const auto first_context = gt1 ? 227 : 227 + std::min(4u, 1 + eq1);
    const auto unary_context = 232 + std::min(4u, gt1);
    std::vector<Bin> bins{{0, first_context, magnitude > 1}};
    if (magnitude > 1) {
        for (unsigned n = 2; n < std::min(magnitude, 15u); ++n) bins.push_back({0, unary_context, true});
        if (magnitude < 15) {
            bins.push_back({0, unary_context, false});
        } else {
            // Exp-Golomb order zero for magnitude minus 15.
            const unsigned code = magnitude - 14;
            unsigned order = 0;
            for (unsigned value = code; value > 1; value >>= 1) ++order;
            for (unsigned n = 0; n < std::min(order, 15u); ++n) bins.push_back({1, 0, true});
            if (order >= 15) return bins;
            bins.push_back({1, 0, false});
            for (unsigned shift = order; shift != 0; --shift) bins.push_back({1, 0, bool(code & (1u << (shift - 1)))});
        }
    }
    bins.push_back({1, 0, negative});
    return bins;
}

Result result(const Vavc_cabac_i16_dc_level& dut) {
    return {dut.out_tag, dut.out_error, static_cast<int16_t>(dut.out_level)};
}

unsigned run(Vavc_cabac_i16_dc_level& dut, unsigned tag, unsigned magnitude, bool negative,
             unsigned eq1, unsigned gt1, int fault, unsigned stalls) {
    const auto bins = encoded_level(magnitude, negative, eq1, gt1);
    check(dut.in_ready && !dut.out_valid && !dut.bin_req_valid && !dut.bin_rsp_ready, "level lane not idle at start");
    dut.in_valid = 1;
    dut.in_tag = tag;
    dut.in_eq1 = eq1;
    dut.in_gt1 = gt1;
    tick(dut);
    dut.in_valid = 0;
    dut.in_tag = ~tag;
    dut.in_eq1 = ~eq1;
    dut.in_gt1 = ~gt1;
    unsigned issued = 0;
    for (auto bin : bins) {
        const auto delay = (tag + issued) % (stalls + 1);
        for (unsigned i = 0; i <= delay; ++i) {
            check(dut.bin_req_valid && dut.bin_req_mode == bin.mode && dut.bin_req_context == bin.context &&
                  !dut.bin_rsp_ready && !dut.out_valid && !dut.in_ready, "wrong level bin, context or stalled request");
            if (i < delay) tick(dut);
        }
        dut.bin_req_ready = 1;
        tick(dut);
        dut.bin_req_ready = 0;
        for (unsigned i = 0; i <= delay; ++i) {
            check(dut.bin_rsp_ready && !dut.bin_req_valid && !dut.out_valid && !dut.in_ready, "level bin did not wait for its reply");
            if (i < delay) tick(dut);
        }
        const bool fail = static_cast<int>(issued) == fault;
        dut.bin_rsp_valid = 1;
        dut.bin_rsp_value = bin.value;
        dut.bin_rsp_error = fail;
        tick(dut);
        dut.bin_rsp_valid = 0;
        ++issued;
        if (fail) break;
    }
    check(fault < 0 || static_cast<int>(issued) == fault + 1, "expected error position did not run");
    const bool error = eq1 + gt1 > 15 || magnitude > (negative ? 32768u : 32767u) || fault >= 0;
    const int level = error ? 0 : negative ? -static_cast<int>(magnitude) : static_cast<int>(magnitude);
    const Result expected{tag, error, level};
    for (unsigned i = 0; i <= stalls; ++i) {
        check(dut.out_valid && result(dut) == expected && !dut.in_ready && !dut.bin_req_valid && !dut.bin_rsp_ready,
              "signed output, error status or hold differs");
        if (i < stalls) tick(dut);
    }
    dut.out_ready = 1;
    tick(dut);
    dut.out_ready = 0;
    return issued;
}
}

int main(int argc, char** argv) try {
    if (argc != 2) throw std::runtime_error("expected a stall count");
    const unsigned stalls = std::stoi(argv[1]);
    Vavc_cabac_i16_dc_level dut;
    reset(dut);
    unsigned tag = 0, count_pairs = 0;
    uint64_t bins = 0;
    for (unsigned magnitude = 1; magnitude <= 32768; ++magnitude) {
        for (bool negative : {false, true}) {
            bins += run(dut, tag++, magnitude, negative, 0, 0, -1, stalls);
        }
    }
    for (unsigned eq1 = 0; eq1 <= 15; ++eq1) {
        for (unsigned gt1 = 0; gt1 + eq1 <= 15; ++gt1) {
            for (unsigned magnitude : {1u, 2u, 14u, 15u, 127u}) {
                bins += run(dut, tag++, magnitude, true, eq1, gt1, -1, stalls);
            }
            ++count_pairs;
        }
    }
    for (unsigned magnitude : {32769u, 32781u, 32782u, 65536u}) {
        bins += run(dut, tag++, magnitude, true, 0, 0, -1, stalls);
    }
    bins += run(dut, tag++, 4, false, 13, 3, -1, stalls);
    bins += run(dut, tag++, 4, false, 31, 31, -1, stalls);
    const unsigned faults = encoded_level(32768, true, 3, 4).size();
    for (unsigned bin = 0; bin < faults; ++bin) {
        bins += run(dut, tag++, 32768, true, 3, 4, static_cast<int>(bin), stalls);
    }
    std::cout << "AVC_I16_DC_LEVEL_PASS signed_cases=65536 count_pairs=" << count_pairs
              << " faults=" << faults << " overflow_syntax_cases=4 invalid_counts=2 compared_bins=" << bins
              << " stalls=" << stalls << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
