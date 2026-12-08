#include "Vavc_uhd_i420_scale.h"

#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <vector>

namespace {
constexpr unsigned width = 3840, height = 2160;
constexpr unsigned luma_bytes = width * height;
constexpr unsigned chroma_bytes = luma_bytes / 4;
constexpr unsigned frame_bytes = luma_bytes + 2 * chroma_bytes;
constexpr unsigned hd_bytes = frame_bytes / 4;
constexpr uint64_t base = 0x1ff000000;

using Source = std::vector<uint8_t>;

void require(bool condition, const char *message) {
    if (!condition) throw std::runtime_error(message);
}

void tick(Vavc_uhd_i420_scale &dut) {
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

Source two_by_two(const Source &source) {
    Source target;
    target.reserve(hd_bytes);
    for (unsigned plane = 0; plane < 3; ++plane) {
        const unsigned pitch = plane ? width / 2 : width;
        const unsigned rows = plane ? height / 2 : height;
        const unsigned start = plane ? luma_bytes + (plane - 1) * chroma_bytes : 0;
        for (unsigned y = 0; y < rows; y += 2)
            for (unsigned x = 0; x < pitch; x += 2) {
                const unsigned offset = start + y * pitch + x;
                const unsigned sum = source[offset] + source[offset + 1] + source[offset + pitch] + source[offset + pitch + 1];
                target.push_back((sum + 2) / 4);
            }
    }
    return target;
}

struct AxiReadModel {
    struct Burst { unsigned offset, received, due; };
    const Source &frame;
    const bool stalled, fault;
    std::deque<Burst> pending;
    std::optional<uint64_t> held_offer;
    unsigned offers = 0, responses = 0, peak = 0;

    void drive(Vavc_uhd_i420_scale &dut, unsigned cycle) {
        dut.arready = !stalled || cycle % 19 >= 4;
        dut.rvalid = !pending.empty() && cycle >= pending.front().due && (!stalled || cycle % 13 >= 3);
        if (!dut.rvalid) return;
        const auto &burst = pending.front();
        dut.rlast = burst.received == 7;
        dut.rid = 2;
        dut.rresp = fault && responses == 512 ? 2 : 0;
        const auto offset = burst.offset + burst.received * 32;
        for (unsigned word = 0; word < 8; ++word) {
            dut.rdata[word] = 0;
            for (unsigned byte = 0; byte < 4; ++byte)
                dut.rdata[word] |= uint32_t(frame[offset + 4 * word + byte]) << (8 * byte);
        }
    }

    void advance(Vavc_uhd_i420_scale &dut, unsigned cycle) {
        if (held_offer) require(dut.arvalid && *held_offer == dut.araddr, "AR offer changed while held by DDR");
        held_offer.reset();
        if (dut.rvalid && dut.rready) {
            ++responses;
            if (++pending.front().received == 8) pending.pop_front();
        }
        if (dut.arvalid) {
            if (!dut.arready) held_offer = dut.araddr;
            else {
                require(dut.araddr == base + offers * 256 && dut.araddr + 256 <= base + frame_bytes &&
                        dut.arlen == 7, "a DDR read was repeated or escaped the pinned linear surface");
                pending.push_back({offers * 256, 0, cycle + (stalled ? 11 + cycle % 9 : 1)});
                ++offers;
                if (pending.size() > peak) peak = pending.size();
                require(peak <= 4, "read-ahead accepted more than four pending bursts");
            }
        }
    }
};

void launch(Vavc_uhd_i420_scale &dut, uint64_t address, unsigned handle) {
    dut.surface_base = address;
    dut.surface_handle = handle;
    dut.start_valid = 1;
    dut.done_ready = dut.scaled_ready = dut.arready = dut.rvalid = 0;
    dut.eval();
    require(dut.start_ready, "reader could not accept a new fenced surface");
    tick(dut);
    dut.start_valid = 0;
}

void acknowledge(Vavc_uhd_i420_scale &dut, unsigned handle, bool fault) {
    for (unsigned hold = 0; hold < 3; ++hold) {
        require(dut.done_valid && dut.done_error == fault && dut.done_handle == handle &&
                !dut.start_ready && !dut.scaled_valid, "scaled surface fence or lease changed");
        tick(dut);
    }
    dut.done_ready = 1;
    tick(dut);
    require(!dut.done_valid && dut.start_ready, "scaler failed to release the fenced completion");
}

void verify(Vavc_uhd_i420_scale &dut, const Source &frame, unsigned handle, bool stalled, bool fault,
             const char *label, const char *output = nullptr) {
    launch(dut, base, handle);
    auto expected = two_by_two(frame);
    AxiReadModel bus{frame, stalled, fault, {}, {}, 0, 0, 0};
    unsigned bytes = 0;
    std::vector<uint8_t> captured;
    captured.reserve(hd_bytes);
    std::optional<std::pair<unsigned, bool>> held_pixel;
    for (unsigned cycle = 0; cycle < frame_bytes; ++cycle) {
        dut.scaled_ready = !stalled || cycle % 11 >= 3;
        bus.drive(dut, cycle);
        dut.eval();
        if (held_pixel && !(dut.done_valid && fault))
            require(dut.scaled_valid && held_pixel->first == dut.scaled_pixels && held_pixel->second == bool(dut.scaled_last),
                    "scaled output changed under backpressure");
        held_pixel.reset();
        if (dut.scaled_valid) {
            if (!dut.scaled_ready) held_pixel = {dut.scaled_pixels, dut.scaled_last};
            else {
                require(bytes + 2 <= expected.size() && dut.scaled_last == (bytes + 2 == expected.size()),
                        "scaled plane or final picture extent changed");
                for (unsigned component = 0; component < 2; ++component) {
                    const auto actual = uint8_t(dut.scaled_pixels >> (8 * component));
                    require(actual == expected[bytes++], "2x2 scaled Sony sample differs from the independent arithmetic");
                    captured.push_back(actual);
                }
            }
        }
        bus.advance(dut, cycle);
        if (dut.done_valid) {
            require(bus.pending.empty() && !bus.held_offer && bus.responses == bus.offers * 8,
                    "surface released while a bank read was in flight");
            if (fault)
                require(bytes > 0 && bytes < hd_bytes && bus.responses > 512 && bus.responses < frame_bytes / 32,
                        "read fault did not quarantine a partial provisional surface");
            else
                require(bytes == hd_bytes && bus.responses == frame_bytes / 32,
                        "the scaler did not consume and retire the complete surface");
            acknowledge(dut, handle, fault);
            if (output) {
                std::ofstream image(output, std::ios::binary);
                image.write(reinterpret_cast<const char *>(captured.data()), captured.size());
                require(bool(image), "could not retain the scaled I420 output");
            }
            std::cout << label << ' ' << cycle + 1 << ' ' << bytes << ' ' << bus.offers << ' '
                      << bus.responses << ' ' << bus.peak << '\n';
            return;
        }
        tick(dut);
    }
    throw std::runtime_error("fenced surface scaler timed out");
}
}

int main(int argc, const char **argv) try {
    require(argc == 5, "usage: i420_scale_tb ORIGINAL_B.i420 ORIGINAL_P.i420 OUTPUT_B.i420 OUTPUT_P.i420");
    const auto b = read_surface(argv[1]);
    const auto p = read_surface(argv[2]);
    Vavc_uhd_i420_scale dut;
    dut.reset = 1;
    dut.start_valid = dut.done_ready = dut.arready = dut.rvalid = dut.scaled_ready = 0;
    tick(dut);
    dut.reset = 0;
    launch(dut, base + 32, 71);
    require(!dut.arvalid, "bad surface alignment reached the DDR reader");
    acknowledge(dut, 71, true);
    verify(dut, b, 5, false, false, "native-b", argv[3]);
    verify(dut, p, 12, true, false, "native-p-stalled", argv[4]);
    verify(dut, p, 3, true, true, "ddr-fault");
    verify(dut, p, 4, true, false, "native-p-retry");
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
