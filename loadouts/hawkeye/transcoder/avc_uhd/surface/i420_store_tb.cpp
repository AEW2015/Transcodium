#include "Vavc_uhd_i420_store.h"

#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string_view>
#include <vector>

namespace {
constexpr unsigned width = 3840, height = 2160;
constexpr unsigned luma_bytes = width * height;
constexpr unsigned chroma_bytes = luma_bytes / 4;
constexpr unsigned frame_bytes = luma_bytes + 2 * chroma_bytes;
constexpr unsigned mb_columns = width / 16;
constexpr unsigned chunks = mb_columns * (height / 16) * 12;
constexpr uint64_t base = 0x1ff000000;
constexpr unsigned handle = 4381;

using Source = std::vector<uint8_t>;
using Words = std::array<uint32_t, 8>;

void require(bool condition, const char *message) {
    if (!condition) throw std::runtime_error(message);
}

void tick(Vavc_uhd_i420_store &dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

Source read_surface(const char *path) {
    Source raw(frame_bytes);
    std::ifstream input(path, std::ios::binary);
    require(bool(input.read(reinterpret_cast<char *>(raw.data()), raw.size())) &&
            input.peek() == std::char_traits<char>::eof(), "expected one exact UHD I420 source");
    return raw;
}

void drive_chunk(Vavc_uhd_i420_store &dut, const Source &frame, unsigned ordinal) {
    const unsigned index = ordinal % 12;
    const unsigned mb = ordinal / 12;
    const unsigned plane = index < 4 ? 0 : (index - 4) / 4 + 1;
    const unsigned side = plane ? 4 : 8;
    const unsigned stride = plane ? width / 2 : width;
    const unsigned origin_x = (mb % mb_columns) * (2 * side) + (index % 2) * side;
    const unsigned origin_y = (mb / mb_columns) * (2 * side) + (index / 2 % 2) * side;
    const unsigned plane_offset = plane ? luma_bytes + (plane - 1) * chroma_bytes : 0;
    dut.chunk_index = index;
    dut.chunk_last = index == 11;
    for (unsigned word = 0; word < 16; ++word) dut.chunk_pixels[word] = 0;
    for (unsigned row = 0; row < side; ++row) {
        for (unsigned col = 0; col < side; ++col) {
            const auto offset = row * side + col;
            const auto value = frame[plane_offset + (origin_y + row) * stride + origin_x + col];
            dut.chunk_pixels[offset / 4] |= uint32_t(value) << (8 * (offset % 4));
        }
    }
}

struct AxiSink {
    const Source &frame;
    const bool stalled, fault;
    std::optional<uint64_t> address, held_aw;
    std::optional<Words> payload, held_w;
    std::deque<unsigned> pending;
    std::vector<bool> written;
    unsigned pairs = 0, replies = 0, peak = 0;

    AxiSink(const Source &source, bool with_stalls, bool inject_fault)
        : frame(source), stalled(with_stalls), fault(inject_fault), written(frame_bytes / 32) {}

    void drive(Vavc_uhd_i420_store &dut, unsigned cycle) {
        dut.awready = !address && (!stalled || cycle % 13 >= 3);
        dut.wready = !payload && (!stalled || cycle % 17 >= 4);
        dut.bvalid = !pending.empty() && cycle >= pending.front();
        dut.bresp = fault && replies == 0 ? 2 : 0;
        dut.bid = 0;
    }

    void advance(Vavc_uhd_i420_store &dut, unsigned cycle) {
        if (held_aw) require(dut.awvalid && *held_aw == dut.awaddr, "AW changed under backpressure");
        if (held_w) {
            require(dut.wvalid && dut.wstrb == UINT32_MAX, "W vanished under backpressure");
            for (unsigned word = 0; word < 8; ++word)
                require((*held_w)[word] == dut.wdata[word], "W payload changed under backpressure");
        }
        if (dut.bvalid && dut.bready) {
            pending.pop_front();
            ++replies;
        }
        held_aw.reset();
        if (dut.awvalid) {
            if (!dut.awready) held_aw = dut.awaddr;
            else address = dut.awaddr;
        }
        held_w.reset();
        if (dut.wvalid) {
            require(dut.wstrb == UINT32_MAX, "unexpected byte mask for a full I420 beat");
            Words data{};
            for (unsigned word = 0; word < 8; ++word) data[word] = dut.wdata[word];
            if (!dut.wready) held_w = data;
            else payload = data;
        }
        if (!address || !payload) return;
        require(*address >= base && *address + 32 <= base + frame_bytes && (*address % 32 == 0),
                "an accepted write escaped the aligned surface");
        const auto offset = *address - base;
        if (fault) {
            const bool first_y_band = offset < 16 * width;
            const bool first_cb_band = offset >= luma_bytes && offset < luma_bytes + 4 * width;
            const bool first_cr_band = offset >= luma_bytes + chroma_bytes && offset < luma_bytes + chroma_bytes + 4 * width;
            require(first_y_band || first_cb_band || first_cr_band, "faulted writer published another band");
        }
        require(!written[offset / 32], "I420 address was written twice");
        written[offset / 32] = true;
        for (unsigned byte = 0; byte < 32; ++byte) {
            const auto actual = uint8_t((*payload)[byte / 4] >> (8 * (byte % 4)));
            require(actual == frame[offset + byte], "I420 write differs from the accepted native input");
        }
        pending.push_back(cycle + (stalled ? 9 + cycle % 12 : 1));
        if (pending.size() > peak) peak = pending.size();
        require(peak <= 8, "DDR write response exceeded the eight fenced credits");
        address.reset();
        payload.reset();
        ++pairs;
    }

    bool drained() const {
        return !address && !payload && !held_aw && !held_w && pending.empty() && pairs == replies;
    }
};

void launch(Vavc_uhd_i420_store &dut, uint64_t address) {
    dut.start_valid = 1;
    dut.surface_base = address;
    dut.surface_handle = handle;
    dut.done_ready = 0;
    dut.chunk_valid = dut.chunk_error = 0;
    dut.bvalid = 0;
    dut.eval();
    require(dut.start_ready, "new surface was blocked after the preceding fence");
    tick(dut);
    dut.start_valid = 0;
}

void release_report(Vavc_uhd_i420_store &dut, uint64_t address, bool failure) {
    for (unsigned delay = 0; delay < 3; ++delay) {
        dut.eval();
        require(dut.done_valid && dut.done_error == failure && dut.done_base == address &&
                dut.done_handle == handle && !dut.start_ready, "held surface completion changed");
        tick(dut);
    }
    dut.done_ready = 1;
    tick(dut);
    require(!dut.done_valid && dut.start_ready, "completion did not release its surface slot");
}

void reject_extent(Vavc_uhd_i420_store &dut, uint64_t address) {
    launch(dut, address);
    require(!dut.awvalid && !dut.wvalid && !dut.chunk_ready, "invalid aperture admitted a write");
    release_report(dut, address, true);
}

void reject_chunk(Vavc_uhd_i420_store &dut) {
    launch(dut, base);
    dut.chunk_valid = 1;
    dut.chunk_index = 1;
    dut.chunk_last = 0;
    dut.eval();
    require(dut.chunk_ready, "invalid chunk was not accepted for response");
    tick(dut);
    dut.chunk_valid = 0;
    require(!dut.awvalid && !dut.wvalid, "invalid first chunk escaped to memory");
    release_report(dut, base, true);
}

void verify(Vavc_uhd_i420_store &dut, const Source &frame, bool stalled, bool fault, const char *label, bool prefetch) {
    launch(dut, base);
    AxiSink sink(frame, stalled, fault);
    unsigned next = 0;
    bool held_chunk = false;
    for (unsigned cycle = 0; cycle < chunks * 16; ++cycle) {
        dut.chunk_valid = next < chunks && (held_chunk || !stalled || cycle % 11 != 2);
        if (dut.chunk_valid) drive_chunk(dut, frame, next);
        sink.drive(dut, cycle);
        dut.eval();

        held_chunk = dut.chunk_valid && !dut.chunk_ready;
        if (dut.chunk_valid && dut.chunk_ready) ++next;
        sink.advance(dut, cycle);
        if (dut.done_valid) {
            require(sink.drained(), "surface completion preceded the final DDR response");
            if (fault) {
                const unsigned first_band = 12 * mb_columns;
                const bool bounded_accepts = prefetch ? next > first_band && next <= 2 * first_band : next == first_band;
                require(bounded_accepts && sink.pairs > 0 && sink.pairs <= 8,
                        "faulted writer exceeded its input or outstanding write credits");
            } else {
                require(next == chunks && sink.pairs == frame_bytes / 32,
                        "a complete surface did not write each aligned beat exactly once");
            }
            dut.chunk_valid = dut.bvalid = 0;
            release_report(dut, base, fault);
            std::cout << label << ' ' << cycle + 1 << ' ' << sink.pairs << ' ' << sink.replies << ' ' << sink.peak;
            if (prefetch) std::cout << ' ' << next;
            std::cout << '\n';
            return;
        }
        tick(dut);
    }
    throw std::runtime_error("I420 surface store timed out");
}
}

int main(int argc, const char **argv) try {
    const bool prefetch = argc == 4 && std::string_view(argv[3]) == "--prefetch";
    require(argc == 3 || prefetch, "usage: i420_store_tb ORIGINAL_B.i420 ORIGINAL_P.i420 [--prefetch]");
    const auto b = read_surface(argv[1]);
    const auto p = read_surface(argv[2]);
    Vavc_uhd_i420_store dut;
    dut.reset = 1;
    dut.start_valid = dut.chunk_valid = dut.awready = dut.wready = dut.bvalid = dut.done_ready = 0;
    tick(dut);
    dut.reset = 0;
    reject_extent(dut, base + 1);
    reject_extent(dut, (uint64_t{1} << 33) - 32);
    reject_chunk(dut);
    verify(dut, b, false, false, "native-b", prefetch);
    verify(dut, p, true, false, "native-p-stalled", prefetch);
    verify(dut, p, true, true, "ddr-fault", prefetch);
    verify(dut, p, false, false, "native-p-retry", prefetch);
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
