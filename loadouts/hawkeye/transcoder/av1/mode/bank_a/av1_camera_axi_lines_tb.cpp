#include "Vav1_camera_axi_lines.h"
#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <vector>

constexpr uint32_t uv_offset = 2073600;
constexpr uint32_t end_offset = 3110400;
constexpr uint64_t luma_base_0 = 0x102800000;
constexpr uint64_t chroma_base_0 = 0x103100000;

static void check(bool result, const char* reason) {
    if (!result) throw std::runtime_error(reason);
}

static void tick(Vav1_camera_axi_lines& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static void begin_surface(Vav1_camera_axi_lines& dut, uint64_t y, uint64_t uv) {
    check(dut.surface_start_ready, "previous surface still active");
    dut.surface_y = y;
    dut.surface_uv = uv;
    dut.surface_start_valid = 1;
    dut.eval();
    tick(dut);
    dut.surface_start_valid = 0;
    dut.eval();
}

static void finish_surface(Vav1_camera_axi_lines& dut) {
    dut.surface_finish_valid = 1;
    dut.eval();
    check(dut.surface_finish_ready && !dut.req_ready && !dut.arvalid && !dut.rready, "surface retired with outstanding work");
    tick(dut);
    dut.surface_finish_valid = 0;
    dut.eval();
    check(dut.surface_start_ready && !dut.req_ready, "new lease admitted incorrectly");
}

enum class Fault { none, nonterminal, bad_id, error_response };

static uint32_t data_word(uint64_t address, unsigned index) {
    return static_cast<uint32_t>((address + index * 4) * 0x9e3779b9u) ^ static_cast<uint32_t>(address >> 32);
}

static uint64_t native_address(uint64_t y, uint64_t uv, uint32_t offset) {
    return offset < uv_offset ? y + offset : uv + offset - uv_offset;
}

struct Coverage {
    unsigned word_responses = 0, ar_stalls = 0, rsp_stalls = 0, faults = 0;
    std::vector<uint64_t> ar_addresses;
};

static void pair(Vav1_camera_axi_lines& dut, uint64_t y, uint64_t uv, const std::array<uint32_t, 2>& offsets,
                 unsigned requests, unsigned errors, Fault fault, const std::vector<uint64_t>& expected_ar,
                 Coverage& coverage) {
    unsigned sent = 0, received = 0, failed = 0, stalled_ports = 0;
    std::array<uint64_t, 2> stalled_data{};
    unsigned stalled_errors = 0, beat_count = 0, delay = 0;
    bool ar_stalled = false;
    uint64_t prior_ar = 0, pending = 0;
    std::vector<uint64_t> observed_ar;
    dut.req_offset[0] = offsets[0];
    dut.req_offset[1] = offsets[1];
    for (unsigned cycle = 0; cycle < 140 && received != requests; ++cycle) {
        dut.req_valid = requests & ~sent;
        dut.rsp_ready = cycle % 9 == 7 ? 3 : 0;
        dut.arready = cycle % 7 == 0;
        dut.rvalid = pending && cycle >= delay;
        dut.rlast = fault != Fault::nonterminal || beat_count == 1;
        dut.rid = fault == Fault::bad_id ? 7 : 2;
        dut.rresp = fault == Fault::error_response ? 2 : 0;
        for (unsigned i = 0; i < 8; ++i) dut.rdata[i] = data_word(pending, i);
        dut.eval();
        sent |= dut.req_valid & dut.req_ready;
        if (ar_stalled) check(dut.arvalid && dut.araddr == prior_ar, "AR changed while stalled");
        ar_stalled = dut.arvalid && !dut.arready;
        prior_ar = dut.araddr;
        coverage.ar_stalls += ar_stalled;
        if (dut.arvalid && dut.arready) {
            check(!pending && !dut.arlen && dut.arid == 2 && !(dut.araddr & 31), "invalid AXI issue");
            pending = dut.araddr;
            observed_ar.push_back(pending);
            delay = cycle + 4;
            beat_count = 0;
        }
        if (dut.rvalid && dut.rready) {
            if (dut.rlast) pending = 0;
            else {
                ++beat_count;
                delay = cycle + 3;
            }
        }
        if (pending) check(!dut.surface_finish_ready, "surface fence missed an outstanding read");
        for (unsigned port = 0; port < 2; ++port) {
            const unsigned bit = 1u << port;
            if (stalled_ports & bit)
                check((dut.rsp_valid & bit) && dut.rsp_data[port] == stalled_data[port] &&
                      (dut.rsp_error & bit) == (stalled_errors & bit), "stalled response changed");
            if (!(dut.rsp_valid & bit)) continue;
            check(!(received & bit), "duplicate word response");
            const bool error = dut.rsp_error & bit;
            const uint64_t address = native_address(y, uv, offsets[port]);
            const uint64_t line = address & ~31ull;
            const unsigned word = static_cast<unsigned>((address & 31) >> 2);
            const uint64_t expected = static_cast<uint64_t>(data_word(line, word + 1)) << 32 | data_word(line, word);
            check(dut.rsp_data[port] == (error ? 0 : expected), "response data or owner changed");
            if (!(dut.rsp_ready & bit)) continue;
            received |= bit;
            ++coverage.word_responses;
            if (error) {
                failed |= bit;
                ++coverage.faults;
            }
        }
        stalled_ports = dut.rsp_valid & ~dut.rsp_ready;
        stalled_errors = dut.rsp_error;
        stalled_data = {dut.rsp_data[0], dut.rsp_data[1]};
        coverage.rsp_stalls += stalled_ports != 0;
        tick(dut);
    }
    check(sent == requests && received == requests && failed == errors && !pending, "wrong request or response extent");
    check(observed_ar == expected_ar, "AXI address order or cache reuse changed");
    coverage.ar_addresses.insert(coverage.ar_addresses.end(), observed_ar.begin(), observed_ar.end());
}

int main() {
    Vav1_camera_axi_lines dut;
    dut.rst = 1;
    dut.eval();
    tick(dut);
    dut.rst = 0;
    dut.eval();
    Coverage coverage;
    begin_surface(dut, luma_base_0, chroma_base_0);
    pair(dut, luma_base_0, chroma_base_0, {0, 64}, 3, 0, Fault::none, {luma_base_0, luma_base_0 + 64}, coverage);
    pair(dut, luma_base_0, chroma_base_0, {uv_offset + 8, uv_offset + 40}, 3, 0, Fault::none, {chroma_base_0, chroma_base_0 + 32}, coverage);
    pair(dut, luma_base_0, chroma_base_0, {24, 88}, 3, 0, Fault::none, {}, coverage);
    pair(dut, luma_base_0, chroma_base_0, {uv_offset, uv_offset + 48}, 3, 0, Fault::none, {}, coverage);
    pair(dut, luma_base_0, chroma_base_0, {uv_offset - 8, end_offset - 8}, 3, 0, Fault::none,
         {luma_base_0 + uv_offset - 32, chroma_base_0 + end_offset - uv_offset - 32}, coverage);
    check(!dut.surface_error, "legal surface raised an error");
    pair(dut, luma_base_0, chroma_base_0, {1, end_offset}, 3, 3, Fault::none, {}, coverage);
    pair(dut, luma_base_0, chroma_base_0, {32, 0}, 1, 1, Fault::nonterminal, {luma_base_0 + 32}, coverage);
    pair(dut, luma_base_0, chroma_base_0, {32, 0}, 1, 0, Fault::none, {luma_base_0 + 32}, coverage);
    pair(dut, luma_base_0, chroma_base_0, {0, 32}, 2, 2, Fault::bad_id, {luma_base_0 + 32}, coverage);
    pair(dut, luma_base_0, chroma_base_0, {0, 32}, 2, 2, Fault::error_response, {luma_base_0 + 32}, coverage);
    check(dut.surface_error, "surface failure was not sticky");
    finish_surface(dut);
    const uint64_t y1 = luma_base_0 + 0x400000, uv1 = chroma_base_0 + 0x400000;
    begin_surface(dut, y1, uv1);
    pair(dut, y1, uv1, {32, uv_offset + 32}, 3, 0, Fault::none, {y1 + 32, uv1 + 32}, coverage);
    check(!dut.surface_error, "second lease inherited failure");
    finish_surface(dut);
    begin_surface(dut, luma_base_0 + 8, chroma_base_0);
    pair(dut, luma_base_0 + 8, chroma_base_0, {0, uv_offset}, 3, 3, Fault::none, {}, coverage);
    finish_surface(dut);
    begin_surface(dut, 0x1ffffffe0ull, chroma_base_0);
    pair(dut, 0x1ffffffe0ull, chroma_base_0, {0, uv_offset}, 3, 3, Fault::none, {}, coverage);
    finish_surface(dut);
    check(coverage.ar_stalls > 0 && coverage.rsp_stalls > 0, "coverage lacks stalls");
    std::cout << coverage.word_responses << ' ' << coverage.ar_addresses.size() << ' '
              << coverage.ar_stalls << ' ' << coverage.rsp_stalls << ' ' << coverage.faults << '\n';
}
