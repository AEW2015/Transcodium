#ifdef I16_AC_TEST
#include "Vavc_cabac_i16_ac_map.h"
using MapDecoder = Vavc_cabac_i16_ac_map;
constexpr unsigned Coefficients = 15, CodedBase = 89, SignificantBase = 120, LastBase = 181;
constexpr const char* Marker = "AVC_I16_AC_MAP_PASS";
#else
#include "Vavc_cabac_i16_dc_map.h"
using MapDecoder = Vavc_cabac_i16_dc_map;
constexpr unsigned Coefficients = 16, CodedBase = 85, SignificantBase = 105, LastBase = 166;
constexpr const char* Marker = "AVC_I16_DC_MAP_PASS";
#endif

#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <utility>
#include <vector>

namespace {
using Map = uint16_t;
using Bin = std::pair<unsigned, bool>;
constexpr unsigned Inferred = Coefficients - 1;
constexpr Map Dense = (1u << Coefficients) - 1;

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

void tick(MapDecoder& dut) {
    dut.clk = 0;
    dut.eval();
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

struct Neighbour {
    bool available, pcm, block_present, block_coded;
};

Neighbour neighbour(unsigned flags) {
    return {bool(flags & 1), bool(flags & 2), bool(flags & 4), bool(flags & 8)};
}

bool condition(const Neighbour& entry) {
    if (!entry.available) return true;
    if (entry.pcm) return true;
    return entry.block_present && entry.block_coded;
}

std::vector<unsigned> nonzero_positions(Map map) {
    std::vector<unsigned> positions;
    for (unsigned position = 0; position < Coefficients; ++position) {
        if (map & (1u << position)) positions.push_back(position);
    }
    return positions;
}

std::vector<Bin> source_bins(const std::vector<unsigned>& nonzero, bool known,
                             const Neighbour& left, const Neighbour& top) {
    std::vector<Bin> expected;
    if (!known) expected.emplace_back(CodedBase + condition(left) + 2 * condition(top), !nonzero.empty());
    unsigned cursor = 0;
    for (unsigned significant : nonzero) {
        for (; cursor < significant; ++cursor) expected.emplace_back(SignificantBase + cursor, false);
        if (significant < Inferred) {
            expected.emplace_back(SignificantBase + significant, true);
            expected.emplace_back(LastBase + significant, significant == nonzero.back());
            ++cursor;
        }
    }
    return expected;
}

using Result = std::array<uint32_t, 6>;

Result capture(const MapDecoder& dut) {
    return {dut.out_tag, dut.out_error, dut.out_coded, dut.out_significant, dut.out_last, dut.out_nonzero};
}

void start(MapDecoder& dut, unsigned tag, bool known, bool coded,
           const Neighbour& left, const Neighbour& top) {
    check(dut.in_ready && !dut.out_valid && !dut.bin_req_valid && !dut.bin_rsp_ready, "idle handshake differs");
    dut.in_tag = tag;
    dut.in_coded_known = known;
    dut.in_coded = coded;
    dut.left_available = left.available;
    dut.left_pcm = left.pcm;
    dut.top_available = top.available;
    dut.top_pcm = top.pcm;
#ifdef I16_AC_TEST
    dut.left_block_present = left.block_present;
    dut.left_block_coded = left.block_coded;
    dut.top_block_present = top.block_present;
    dut.top_block_coded = top.block_coded;
#else
    dut.left_i16 = left.block_present;
    dut.left_dc_coded = left.block_coded;
    dut.top_i16 = top.block_present;
    dut.top_dc_coded = top.block_coded;
#endif
    dut.in_valid = 1;
    tick(dut);
    dut.in_valid = 0;
    // Captured metadata must survive input changes while the block is active.
    dut.in_tag = ~tag;
    dut.left_available = !left.available;
    dut.top_available = !top.available;
    dut.eval();
}

void run_bin(MapDecoder& dut, Bin expected, bool error, unsigned stalls) {
    for (unsigned i = 0; i <= stalls; ++i) {
        check(dut.bin_req_valid && dut.bin_req_context == expected.first && !dut.in_ready &&
              !dut.bin_rsp_ready && !dut.out_valid, "bin request context, order or hold differs");
        if (i < stalls) tick(dut);
    }
    dut.bin_req_ready = 1;
    tick(dut);
    dut.bin_req_ready = 0;
    for (unsigned i = 0; i <= stalls; ++i) {
        check(dut.bin_rsp_ready && !dut.bin_req_valid && !dut.out_valid && !dut.in_ready, "issued bin was not outstanding");
        if (i < stalls) tick(dut);
    }
    dut.bin_rsp_value = expected.second;
    dut.bin_rsp_error = error;
    dut.bin_rsp_valid = 1;
    tick(dut);
    dut.bin_rsp_valid = 0;
}

unsigned test(MapDecoder& dut, unsigned tag, Map mask, bool known, Neighbour left, Neighbour top,
              int error_at, unsigned stalls) {
    const auto significant = nonzero_positions(mask);
    const auto bins = source_bins(significant, known, left, top);
    start(dut, tag, known, mask != 0, left, top);
    unsigned issued = 0;
    for (Bin bin : bins) {
        const bool error = static_cast<int>(issued) == error_at;
        run_bin(dut, bin, error, (tag + issued) % (stalls + 1));
        ++issued;
        if (error) break;
    }
    check(error_at < 0 || issued == static_cast<unsigned>(error_at + 1), "directed error did not occur");
    const Result expected = error_at >= 0 ? Result{tag, 1, 0, 0, 0, 0} :
        Result{tag, 0, mask != 0, mask, significant.empty() ? 0 : significant.back(), unsigned(significant.size())};
    for (unsigned i = 0; i <= stalls; ++i) {
        check(dut.out_valid && capture(dut) == expected && !dut.in_ready && !dut.bin_req_valid && !dut.bin_rsp_ready,
              "map result, terminal handoff or stall differs");
        if (i < stalls) tick(dut);
    }
    dut.out_ready = 1;
    tick(dut);
    dut.out_ready = 0;
    return issued;
}

void reset(MapDecoder& dut) {
    dut.rst = 1;
    dut.in_valid = dut.out_ready = dut.bin_req_ready = dut.bin_rsp_valid = 0;
    tick(dut);
    dut.rst = 0;
    dut.eval();
    check(dut.in_ready && !dut.out_valid && !dut.bin_req_valid && !dut.bin_rsp_ready, "reset left an outstanding bin");
}
}

int main(int argc, char** argv) try {
    if (argc != 2) throw std::runtime_error("expected a stall count");
    const unsigned stalls = std::stoi(argv[1]);
    const Neighbour absent = neighbour(0);
    MapDecoder dut;
    reset(dut);
    unsigned tag = 0;
    uint64_t bins = 0;
    for (unsigned mask = 0; mask <= Dense; ++mask) {
        bins += test(dut, tag++, Map(mask), true, absent, absent, -1, stalls);
    }
    unsigned cbf_cases = 0;
    for (unsigned left = 0; left < 16; ++left) {
        for (unsigned top = 0; top < 16; ++top) {
            for (Map mask : {Map(0), Map((3u << (Inferred - 1)) | 0x0124)}) {
                bins += test(dut, tag++, mask, false, neighbour(left), neighbour(top), -1, stalls);
                ++cbf_cases;
            }
        }
    }
    // Inject a failed reply at every bin of a maximally dense block.
    const unsigned errors = source_bins(nonzero_positions(Dense), false, absent, absent).size();
    for (unsigned bin = 0; bin < errors; ++bin) {
        bins += test(dut, tag++, Dense, false, absent, absent, static_cast<int>(bin), stalls);
    }
    start(dut, tag++, true, true, absent, absent);
    dut.bin_req_ready = 1;
    tick(dut);
    check(dut.bin_rsp_ready, "reset test did not leave one outstanding bin");
    reset(dut);
    bins += test(dut, tag++, Map(1u << Inferred), true, absent, absent, -1, stalls);
    std::cout << Marker << " masks=" << (1u << Coefficients) << " cbf_cases=" << cbf_cases << " errors=" << errors
              << " compared_bins=" << bins << " stalls=" << stalls << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
