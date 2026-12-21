#include "Vprores_half_nv12_bank2b.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <vector>

namespace {
constexpr unsigned Width = 1920;
constexpr unsigned Luma = Width * 1080;
constexpr unsigned FrameBytes = Luma * 3 / 2;
constexpr unsigned Base = 0x1400000;
using Line = std::array<std::uint32_t, 8>;

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

std::uint32_t pixel(unsigned i) {
    return (i * 13 + (i >> 5) + (i >> 11) * 7) & 255;
}

class Driver {
    struct Reply { unsigned due; bool error; };
    struct Accepted { bool start, token, decode_done; };
    Vprores_half_nv12_bank2b dut;
    std::deque<Reply> replies;
    std::optional<unsigned> address, stalled_address;
    std::optional<Line> data, stalled_data;
    std::vector<bool> posted = std::vector<bool>(FrameBytes / 32);
    unsigned cycles = 0, writes = 0;
    bool error_reply = false;

    Accepted tick() {
        const bool blocked = cycles % 2000 < 230;
        dut.awready = !blocked && cycles % 7 < 5;
        dut.wready = !blocked && cycles % 11 < 8;
        dut.bvalid = !replies.empty() && replies.front().due <= cycles;
        dut.bresp = dut.bvalid && replies.front().error ? 2 : 0;
        dut.eval();
        const Accepted accepted{bool(dut.start_valid && dut.start_ready), bool(dut.write_valid && dut.write_ready),
                                bool(dut.decode_done_valid && dut.decode_done_ready)};
        Line beat{};
        for (unsigned word = 0; word < beat.size(); ++word) beat[word] = dut.wdata[word];
        if (stalled_address) check(dut.awvalid && dut.awaddr == *stalled_address, "stalled AXI address changed");
        if (stalled_data) check(dut.wvalid && beat == *stalled_data, "stalled AXI data changed");
        stalled_address = dut.awvalid && !dut.awready ? std::optional<unsigned>(dut.awaddr) : std::nullopt;
        stalled_data = dut.wvalid && !dut.wready ? std::optional<Line>(beat) : std::nullopt;
        if (dut.awvalid && dut.awready) {
            check(!address, "accepted a second AW before its W");
            address = dut.awaddr;
        }
        if (dut.wvalid && dut.wready) {
            check(!data && dut.wstrb == 0xffffffffu, "invalid or duplicate W beat");
            data = beat;
        }
        if (dut.bvalid && dut.bready) replies.pop_front();
        if (address && data) {
            check(*address >= Base && *address < Base + FrameBytes && *address % 32 == 0, "unexpected AXI address");
            const unsigned offset = *address - Base;
            check(!posted[offset / 32], "duplicate output line");
            posted[offset / 32] = true;
            for (unsigned byte = 0; byte < 32; ++byte)
                check((((*data)[byte / 4] >> (8 * (byte % 4))) & 255) == pixel(offset + byte), "NV12 byte differs");
            replies.push_back({cycles + 6 + cycles % 15, error_reply && writes == 0});
            address.reset();
            data.reset();
            ++writes;
        }
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        check(++cycles < 3'000'000, "row writer timeout");
        return accepted;
    }

public:
    unsigned stalls = 0;
    Driver() {
        dut.clk = dut.start_valid = dut.write_valid = dut.decode_done_valid = dut.done_ready = dut.quiesce = 0;
        dut.bid = dut.write_offset = dut.write_count = dut.write_data = dut.write_row = dut.decode_status = 0;
        dut.rst = 1;
        tick();
        tick();
        dut.rst = 0;
        tick();
    }

    void start(bool bad_response = false) {
        check(replies.empty() && !address && !data, "prior frame still has AXI debt");
        std::fill(posted.begin(), posted.end(), false);
        writes = 0;
        error_reply = bad_response;
        dut.surface_base = Base;
        dut.start_valid = 1;
        check(tick().start, "writer did not accept the next surface");
        dut.start_valid = 0;
    }

    void token(unsigned offset, unsigned row, unsigned count) {
        std::uint32_t pixels = 0;
        for (unsigned lane = 0; lane < count; ++lane)
            pixels |= pixel(offset + lane * Width) << (8 * lane);
        dut.write_valid = 1;
        dut.write_offset = offset;
        dut.write_count = count;
        dut.write_row = row & 7;
        dut.write_data = pixels;
        while (!tick().token) ++stalls;
        dut.write_valid = 0;
    }

    unsigned finish(unsigned decoder_status, unsigned expected, bool quiesce = false) {
        dut.quiesce = quiesce;
        dut.decode_done_valid = 1;
        dut.decode_status = decoder_status;
        while (!tick().decode_done) {}
        dut.decode_done_valid = 0;
        while (!dut.done_valid) tick();
        for (unsigned held = 0; held < 3; ++held) {
            check(dut.done_valid && dut.done_status == expected && dut.published_base == Base &&
                  dut.surface_valid == (expected == 0), "wrong result or unstable completion");
            check(replies.empty() && !address && !data, "frame reported before draining AXI debt");
            tick();
        }
        dut.done_ready = 1;
        tick();
        dut.done_ready = 0;
        check(dut.quiesced && dut.start_ready == !quiesce, "wrong quiesce status between surfaces");
        dut.quiesce = 0;
        return writes;
    }
};
}

int main() try {
    Driver model;
    model.start();
    for (unsigned row = 0; row < 1080; row += 4)
        for (unsigned col = 0; col < Width; ++col) model.token(row * Width + col, row, 4);
    for (unsigned row = 0; row < 540; row += 2)
        for (unsigned col = 0; col < Width; ++col) model.token(Luma + row * Width + col, row, 2);
    check(model.finish(0, 0, true) == FrameBytes / 32, "missing NV12 lines");
    check(model.stalls > 0, "directed sequence did not stall the input");

    model.start();
    model.token(0, 0, 4);
    model.token(0, 0, 4);
    model.token(1, 0, 4);
    check(model.finish(0, 0xf1) == 0, "colliding tokens published a line");

    model.start();
    model.token(0, 0, 3);
    check(model.finish(0, 0xf1) == 0, "malformed token published a line");

    model.start();
    model.token(0, 0, 4);
    check(model.finish(13, 13) == 0, "failed decoder published a line");

    model.start(true);
    for (unsigned col = 0; col < 32; ++col) model.token(col, 0, 4);
    check(model.finish(0, 0xf2) != 0, "B error case never posted a line");

    model.start();
    model.token(0, 0, 4);
    check(model.finish(0, 0xf3) == 0, "incomplete decoder published a line");
    std::cout << "P4_WRITER_INGRESS_PASS lines=97200 bytes=3110400 stalls=" << model.stalls
              << " independent_aw_w=1 quiesce=1 fault_cases=5 recovery=1\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
