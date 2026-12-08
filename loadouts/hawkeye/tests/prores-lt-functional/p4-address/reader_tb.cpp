#include "Vnv12_coding_unit_reader_window.h"

#include <algorithm>
#include <cstdint>
#include <deque>
#include <iostream>
#include <stdexcept>

namespace {
constexpr uint64_t Luma = 0x2000000;
constexpr uint64_t Chroma = 0x2400000;
constexpr unsigned Pairs = 68 * 60;
constexpr unsigned Reads = Pairs * 24;
constexpr unsigned Samples = Pairs * 768;

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

void tick(Vnv12_coding_unit_reader_window& reader) {
    reader.clk = 1;
    reader.eval();
    reader.clk = 0;
    reader.eval();
}

uint64_t address(unsigned pair, unsigned line) {
    const unsigned band = pair / 60;
    const unsigned column = pair % 60;
    if (line < 16) return Luma + 1920 * std::min(band * 16 + line, 1079u) + column * 32;
    return Chroma + 1920 * std::min(band * 8 + line - 16, 539u) + column * 32;
}

unsigned byte_value(uint64_t offset, unsigned lane) {
    return (offset / 32 + (offset >> 12) + 13 * lane) & 255;
}

unsigned expected_sample(unsigned position) {
    const unsigned pair = position / 768;
    const unsigned unit = (position % 768) / 384;
    const unsigned sample = position % 384;
    if (sample < 256) return byte_value(address(pair, sample / 16), unit * 16 + sample % 16);
    const unsigned chroma = sample - 256;
    const unsigned line = 16 + (chroma % 64) / 8;
    return byte_value(address(pair, line), unit * 16 + (chroma % 8) * 2 + chroma / 64);
}

void submit(Vnv12_coding_unit_reader_window& reader) {
    check(reader.cmd_ready, "reader unavailable at start");
    reader.cmd_valid = 1;
    reader.luma_base = Luma;
    reader.chroma_base = Chroma;
    tick(reader);
    reader.cmd_valid = 0;
}

void whole_picture(Vnv12_coding_unit_reader_window& reader) {
    submit(reader);
    struct Reply { uint64_t address, cycle; };
    std::deque<Reply> replies;
    unsigned ar = 0, samples = 0, stalled_ar = 0, stalled_sample = 0, maximum_debt = 0;
    uint64_t held_address = 0;
    unsigned held_sample = 0;
    bool hold_ar = false, hold_sample = false;
    uint64_t cycle = 0;
    for (; cycle < 5'000'000; ++cycle) {
        reader.arready = cycle % 23 < 19;
        reader.sample_ready = cycle % 31 != 3 && cycle % 31 != 17;
        reader.rvalid = !replies.empty() && replies.front().cycle <= cycle;
        reader.rlast = 1;
        reader.rresp = 0;
        if (reader.rvalid) {
            for (unsigned word = 0; word < 8; ++word) {
                std::uint32_t value = 0;
                for (unsigned lane = 0; lane < 4; ++lane)
                    value |= byte_value(replies.front().address, word * 4 + lane) << (lane * 8);
                reader.rdata[word] = value;
            }
        }
        reader.eval();
        if (reader.done_valid) break;
        check(!hold_ar || (reader.arvalid && reader.araddr == held_address), "stalled AR was lost or changed");
        check(!hold_sample || (reader.sample_valid && reader.sample_data == held_sample), "stalled sample changed");
        hold_ar = reader.arvalid && !reader.arready;
        hold_sample = reader.sample_valid && !reader.sample_ready;
        if (hold_ar) { held_address = reader.araddr; ++stalled_ar; }
        if (hold_sample) { held_sample = reader.sample_data; ++stalled_sample; }
        if (reader.rvalid && reader.rready) replies.pop_front();
        if (reader.arvalid && reader.arready) {
            check(ar < Reads && reader.araddr == address(ar / 24, ar % 24), "AR address or ordering differs");
            replies.push_back({reader.araddr, cycle + 3 + (ar % 11 == 0 ? 5 : 0)});
            ++ar;
            maximum_debt = std::max(maximum_debt, static_cast<unsigned>(replies.size()));
            check(replies.size() <= 8, "read window overcommitted");
        }
        if (reader.sample_valid && reader.sample_ready) {
            check(samples < Samples && reader.sample_data == expected_sample(samples), "raster coding-unit sample differs");
            check(reader.sample_last == (samples == Samples - 1), "wrong end-of-picture sample");
            ++samples;
        }
        tick(reader);
    }
    check(reader.done_valid && reader.done_status == 0 && replies.empty(), "reader failed to drain complete picture");
    check(ar == Reads && samples == Samples && stalled_ar && stalled_sample, "picture extent or stall coverage differs");
    std::cout << "P4_REGISTERED_AR_PICTURE reads=" << ar << " samples=" << samples << " cycles=" << cycle
              << " stalled_ar=" << stalled_ar << " stalled_samples=" << stalled_sample
              << " maximum_debt=" << maximum_debt << '\n';
    reader.done_ready = 1;
    tick(reader);
    reader.done_ready = 0;
}

void bad_reply(Vnv12_coding_unit_reader_window& reader, bool late_last) {
    reader.sample_ready = reader.rvalid = 0;
    submit(reader);
    reader.arready = 0;
    reader.eval();
    for (unsigned delay = 0; !reader.arvalid && delay < 2; ++delay) tick(reader);
    reader.arready = 1;
    for (unsigned read = 0; read < 3; ++read) {
        reader.eval();
        check(reader.arvalid && reader.araddr == address(0, read), "accepted AR cadence changed");
        tick(reader);
    }
    reader.arready = 0;
    reader.rvalid = 1;
    reader.rlast = !late_last;
    reader.rresp = late_last ? 0 : 2;
    reader.eval();
    check(reader.rready && reader.arvalid && reader.araddr == address(0, 3), "missing stalled address during bad reply");
    tick(reader);
    check(reader.arvalid && reader.araddr == address(0, 3) && !reader.done_valid, "the bad reply lost the stalled address");
    if (late_last) {
        reader.rlast = 1;
        tick(reader);
    }
    reader.rvalid = reader.rresp = 0;
    reader.arready = 1;
    tick(reader);
    check(!reader.arvalid && reader.rready, "faulted reader started more requests");
    reader.rvalid = reader.rlast = 1;
    for (unsigned read = 0; read < 3; ++read) {
        reader.eval();
        check(reader.rready && !reader.done_valid && !reader.sample_valid, "faulted reader did not drain the accepted debt");
        tick(reader);
    }
    reader.rvalid = 0;
    check(reader.done_valid && reader.done_status == 2 && !reader.sample_valid, "bad reply failed to produce one error");
    tick(reader);
    check(reader.done_valid, "fault status failed terminal backpressure");
    reader.done_ready = 1;
    tick(reader);
    reader.done_ready = 0;
}
}

int main() try {
    Vnv12_coding_unit_reader_window reader;
    reader.clk = reader.cmd_valid = reader.arready = reader.rvalid = reader.rlast = reader.rresp = 0;
    reader.sample_ready = reader.done_ready = 0;
    reader.reset = 1;
    tick(reader);
    reader.reset = 0;
    reader.eval();
    bad_reply(reader, true);
    bad_reply(reader, false);
    whole_picture(reader);
    std::cout << "P4_REGISTERED_AR_PASS late_last=1 failed_response=1 full_picture_after_fault=1\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
