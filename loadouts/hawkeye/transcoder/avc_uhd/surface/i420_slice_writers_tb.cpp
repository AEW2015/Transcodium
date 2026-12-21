#include "Vavc_uhd_i420_slice_writers.h"

#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <vector>

namespace {
constexpr unsigned width = 3840, height = 2160, y_bytes = width * height;
constexpr unsigned frame_bytes = y_bytes * 3 / 2, mb_columns = width / 16, total_writes = frame_bytes / 32;
constexpr unsigned beats_per_band = width * 24 / 32;
constexpr uint64_t base = 0x1ff000000;
constexpr unsigned handle = 4231;
constexpr std::array<unsigned, 8> first{0, 16, 33, 50, 67, 84, 101, 118};
constexpr std::array<unsigned, 8> rows{16, 17, 17, 17, 17, 17, 17, 17};
using Picture = std::vector<uint8_t>;
using Words = std::array<uint32_t, 8>;

void require(bool valid, const char *message) {
    if (!valid) throw std::runtime_error(message);
}

void tick(Vavc_uhd_i420_slice_writers &dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

Picture read_picture(const char *path) {
    Picture raw(frame_bytes);
    std::ifstream file(path, std::ios::binary);
    require(bool(file.read(reinterpret_cast<char *>(raw.data()), raw.size())) && file.peek() == EOF,
            "the fixture must contain one native UHD I420 picture");
    return raw;
}

void offer(Vavc_uhd_i420_slice_writers &dut, const Picture &picture, unsigned lane, unsigned ordinal) {
    const unsigned kind = ordinal % 12;
    const unsigned mb = ordinal / 12;
    const unsigned plane = kind < 4 ? 0 : (kind - 4) / 4 + 1;
    const unsigned side = plane ? 4 : 8;
    const unsigned stride = plane ? width / 2 : width;
    const unsigned x = (mb % mb_columns * 2 + kind % 2) * side;
    const unsigned y = (first[lane] * 2 + mb / mb_columns * 2 + kind / 2 % 2) * side;
    const unsigned start = plane ? y_bytes + (plane - 1) * y_bytes / 4 : 0;
    dut.chunk_index |= kind << (4 * lane);
    if (kind == 11) dut.chunk_last |= 1U << lane;
    for (unsigned word = 0; word < 16; ++word) dut.chunk_pixels[16 * lane + word] = 0;
    for (unsigned row = 0; row < side; ++row)
        for (unsigned col = 0; col < side; ++col) {
            const unsigned offset = row * side + col;
            const auto value = picture[start + (y + row) * stride + x + col];
            dut.chunk_pixels[lane * 16 + offset / 4] |= uint32_t(value) << (8 * (offset % 4));
        }
}

struct WriteModel {
    struct Address { uint64_t location; unsigned lane; };
    struct Reply { unsigned sequence, due; };
    const Picture &picture;
    const bool stalled, fault;
    std::vector<bool> written = std::vector<bool>(total_writes);
    std::optional<Address> address, held_address;
    std::optional<Words> payload, held_payload;
    std::array<std::deque<Reply>, 8> replies;
    std::array<unsigned, 8> writes{}, retired{};
    unsigned pending = 0, peak = 0, next_reply = 7, total_pairs = 0, greatest_replied = 0, reordered = 0;

    WriteModel(const Picture &input, bool with_stalls, bool with_fault)
        : picture(input), stalled(with_stalls), fault(with_fault) {}

    void drive(Vavc_uhd_i420_slice_writers &dut, unsigned cycle) {
        dut.awready = !address && (!stalled || cycle % 13 >= 3);
        dut.wready = !payload && (!stalled || cycle % 17 >= 3);
        dut.bvalid = 0;
        for (unsigned offset = 0; offset < 8; ++offset) {
            const unsigned i = (next_reply + 8 - offset) % 8;
            if (replies[i].empty() || replies[i].front().due > cycle) continue;
            dut.bvalid = 1;
            dut.bid = i;
            dut.bresp = fault && i == 3 && retired[i] == 0 ? 2 : 0;
            break;
        }
    }

    void advance(Vavc_uhd_i420_slice_writers &dut, unsigned cycle) {
        if (held_address)
            require(dut.awvalid && held_address->location == dut.awaddr && held_address->lane == dut.awid,
                    "an AW offer changed its owner or address during a stall");
        if (held_payload) {
            require(dut.wvalid && dut.wstrb == UINT32_MAX, "a W offer disappeared while stalled");
            for (unsigned word = 0; word < 8; ++word)
                require((*held_payload)[word] == dut.wdata[word], "a W offer changed owner or payload while stalled");
        }
        held_address.reset();
        held_payload.reset();
        if (dut.bvalid) {
            require(dut.bready, "an owned DDR write response was rejected");
            const auto i = dut.bid;
            const auto order = replies[i].front().sequence;
            if (order < greatest_replied) ++reordered;
            if (order > greatest_replied) greatest_replied = order;
            replies[i].pop_front();
            ++retired[i];
            --pending;
            next_reply = (i + 7) % 8;
        }
        if (dut.awvalid) {
            const Address offered{dut.awaddr, dut.awid};
            if (dut.awready) address = offered;
            else held_address = offered;
        }
        if (dut.wvalid) {
            require(dut.wstrb == UINT32_MAX, "a full I420 write omitted byte lanes");
            Words offered{};
            for (unsigned word = 0; word < 8; ++word) offered[word] = dut.wdata[word];
            if (dut.wready) payload = offered;
            else held_payload = offered;
        }
        if (!address || !payload) return;
        const auto lane = address->lane;
        const auto offset = address->location - base;
        require(address->location >= base && offset + 32 <= frame_bytes && offset % 32 == 0 && lane < 8,
                "a paired write escaped its frame or slice");
        const unsigned mb_row = offset < y_bytes ? unsigned(offset) / (16 * width) :
                                unsigned((offset - y_bytes) % (y_bytes / 4)) / (4 * width);
        require(mb_row >= first[lane] && mb_row < first[lane] + rows[lane] && !written[offset / 32],
                "the AWID did not select its own slice rows exactly once");
        for (unsigned byte = 0; byte < 32; ++byte) {
            const auto actual = uint8_t((*payload)[byte / 4] >> (8 * (byte % 4)));
            require(actual == picture[offset + byte], "a parallel slice write differed from the original reconstructed sample");
        }
        written[offset / 32] = true;
        replies[lane].push_back({total_pairs++, cycle + (stalled ? 9 + (cycle + lane * 11) % 41 : 1)});
        ++writes[lane];
        ++pending;
        if (pending > peak) peak = pending;
        require(replies[lane].size() <= 8, "a slice exceeded its DDR write-credit contract");
        address.reset();
        payload.reset();
    }
};

void replay(Vavc_uhd_i420_slice_writers &dut, const Picture &picture, bool stalled, bool fault, const char *label) {
    dut.surface_base = base;
    dut.surface_handle = handle;
    dut.start_valid = 1;
    dut.chunk_valid = dut.chunk_error = dut.bvalid = dut.done_ready = 0;
    dut.eval();
    require(dut.start_ready, "a frame could not acquire its eight writers");
    tick(dut);
    dut.start_valid = 0;
    WriteModel memory(picture, stalled, fault);
    std::array<unsigned, 8> issued{};
    unsigned held = 0;
    for (unsigned cycle = 0; cycle < 12000000; ++cycle) {
        dut.chunk_valid = dut.chunk_last = dut.chunk_index = 0;
        for (unsigned lane = 0; lane < 8; ++lane) {
            const unsigned mask = 1U << lane;
            if (issued[lane] == rows[lane] * mb_columns * 12 || (fault && lane == 3 && memory.retired[lane])) continue;
            if (!stalled || (held & mask) || (cycle + 3 * lane) % 11 >= 3) {
                dut.chunk_valid |= mask;
                offer(dut, picture, lane, issued[lane]);
            }
        }
        memory.drive(dut, cycle);
        dut.eval();
        require(!dut.protocol_fault, "a valid multi-slice transaction triggered protocol quarantine");
        held = dut.chunk_valid & ~dut.chunk_ready;
        for (unsigned lane = 0; lane < 8; ++lane)
            if (((dut.chunk_valid & dut.chunk_ready) >> lane) & 1) ++issued[lane];
        memory.advance(dut, cycle);
        if (dut.done_valid) {
            require(!memory.pending && !memory.address && !memory.payload && !memory.held_address && !memory.held_payload,
                    "the complete surface retired before its final Bank A response");
            for (unsigned lane = 0; lane < 8; ++lane) {
                require(memory.writes[lane] == memory.retired[lane], "a slice released an unretired write");
                if (fault && lane == 3)
                    require(memory.writes[lane] > 0 && memory.writes[lane] <= 8 && issued[lane] == mb_columns * 12,
                            "the failed slice issued beyond its first write band");
                else require(memory.writes[lane] == rows[lane] * beats_per_band && issued[lane] == rows[lane] * mb_columns * 12,
                             "a healthy slice did not cover all original rows");
            }
            if (stalled) require(memory.reordered > 0 && memory.peak > 8, "the DDR schedule did not interleave slice IDs");
            dut.bvalid = dut.chunk_valid = 0;
            for (unsigned hold = 0; hold < 3; ++hold) {
                require(dut.done_valid && dut.done_base == base && dut.done_handle == handle &&
                        dut.done_error == fault && !dut.start_ready, "the held full-surface report changed");
                tick(dut);
            }
            dut.done_ready = 1;
            tick(dut);
            require(dut.start_ready && !dut.done_valid, "frame report did not release the eight lane leases");
            std::cout << label << ' ' << cycle + 1 << ' ' << memory.total_pairs << ' ' << memory.peak << ' '
                      << memory.reordered << ' ' << memory.writes[3] << '\n';
            return;
        }
        tick(dut);
    }
    throw std::runtime_error("the eight-slice writer exceeded its frame replay cycle budget");
}
}

int main(int argc, char **argv) try {
    require(argc == 3, "usage: i420_slice_writers_tb NATIVE_B NATIVE_P");
    const auto b = read_picture(argv[1]);
    const auto p = read_picture(argv[2]);
    Vavc_uhd_i420_slice_writers dut;
    dut.reset = 1;
    dut.start_valid = dut.chunk_valid = dut.bvalid = dut.done_ready = dut.awready = dut.wready = 0;
    tick(dut);
    dut.reset = 0;
    replay(dut, b, false, false, "native-b");
    replay(dut, p, true, true, "one-slice-write-error");
    replay(dut, p, true, false, "native-p-same-instance-retry");
    dut.bvalid = 1;
    dut.bid = 126;
    dut.eval();
    require(!dut.bready, "an unsolicited Bank A BID was accepted");
    tick(dut);
    require(dut.protocol_fault && !dut.start_ready && !dut.done_valid, "an unsolicited BID did not quarantine the writer");
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
