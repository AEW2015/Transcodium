#include "Vavc_uhd_i420_present.h"

#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {
constexpr unsigned width = 3840, height = 2160, luma_bytes = width * height;
constexpr unsigned frame_bytes = luma_bytes * 3 / 2, scaled_bytes = frame_bytes / 4;
constexpr std::array<unsigned, 3> presentation{1, 2, 0};
using Image = std::vector<uint8_t>;

void require(bool valid, const char *message) {
    if (!valid) throw std::runtime_error(message);
}

void tick(Vavc_uhd_i420_present &dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

struct Original {
    unsigned au, index, slot, duration;
    int64_t pts, dts;
    Image frame;
};

void submit(Vavc_uhd_i420_present &dut, const Original &picture, bool write_fault) {
    dut.surface_valid = 1;
    dut.surface_index = picture.index;
    dut.surface_decode_au = picture.au;
    dut.surface_slot = picture.slot;
    dut.surface_pts = picture.pts;
    dut.surface_dts = picture.dts;
    dut.surface_duration = picture.duration;
    dut.surface_write_error = write_fault;
    dut.eval();
    require(dut.surface_ready, "an in-window original decoder surface was rejected at admission");
    tick(dut);
    dut.surface_valid = 0;
    dut.eval();
}

void set_index(Vavc_uhd_i420_present &dut) {
    dut.init_index = 0;
    dut.init_valid = 1;
    dut.eval();
    require(dut.init_ready, "presentation index cannot initialize with live surfaces");
    tick(dut);
    dut.init_valid = 0;
}

uint8_t downscaled(const Image &frame, unsigned i) {
    unsigned plane = 0, stride = width;
    if (i >= luma_bytes / 4) {
        i -= luma_bytes / 4;
        plane = luma_bytes + (i / (luma_bytes / 16)) * (luma_bytes / 4);
        i %= luma_bytes / 16;
        stride /= 2;
    }
    const unsigned offset = plane + (i / (stride / 2)) * (2 * stride) + 2 * (i % (stride / 2));
    return (frame[offset] + frame[offset + 1] + frame[offset + stride] + frame[offset + stride + 1] + 2) / 4;
}

void verify_tags(Vavc_uhd_i420_present &dut, const Original &picture) {
    require(dut.decode_au == picture.au && dut.presentation_index == picture.index && dut.leased_slot == picture.slot &&
            int64_t(dut.pts) == picture.pts && int64_t(dut.dts) == picture.dts && dut.duration == picture.duration,
            "a surface or native timestamp changed across presentation reorder");
}

void replay(Vavc_uhd_i420_present &dut, const std::array<Original, 3> &pictures, bool write_fault, char **paths) {
    set_index(dut);
    submit(dut, pictures[0], false);
    for (unsigned hold = 0; hold < 15; ++hold) {
        require(!dut.arvalid && !dut.scaled_valid && !dut.done_valid && !dut.init_ready,
                "the decoded I picture escaped before the preceding B pictures");
        tick(dut);
    }
    Original duplicate{pictures[0].au, pictures[0].index, 31, pictures[0].duration, pictures[0].pts, pictures[0].dts, {}};
    submit(dut, duplicate, false);
    require(dut.rejected && dut.rejected_slot == 31, "the duplicate rank did not return its own slot");
    submit(dut, pictures[1], false);
    require(!dut.rejected, "the first original B descriptor was rejected");
    submit(dut, pictures[2], write_fault);
    require(!dut.rejected, "the second original B descriptor was rejected");

    struct Burst { unsigned address, beats, due; };
    std::deque<Burst> requests;
    std::array<Image, 3> output;
    std::array<unsigned, 3> retired{};
    unsigned current = 0, ar_count = 0, r_count = 0, report_wait = 0, peak = 0;
    for (unsigned cycle = 0; cycle < 9000000; ++cycle) {
        const auto &picture = pictures[presentation[current]];
        const bool failed = write_fault && picture.au == 2;
        auto &captured = output[current];
        dut.arready = requests.size() < 4 && cycle % 23 >= 3;
        dut.rvalid = !requests.empty() && requests.front().due <= cycle && cycle % 19 >= 3;
        dut.rresp = 0;
        dut.rid = 2;
        if (dut.rvalid) {
            const auto &burst = requests.front();
            const auto offset = burst.address + burst.beats * 32;
            dut.rlast = burst.beats == 7;
            for (unsigned word = 0; word < 8; ++word) {
                dut.rdata[word] = 0;
                for (unsigned byte = 0; byte < 4; ++byte)
                    dut.rdata[word] |= uint32_t(picture.frame[offset + 4 * word + byte]) << (8 * byte);
            }
        }
        dut.scaled_ready = cycle % 11 >= 3;
        dut.done_ready = report_wait == 4;
        dut.eval();
        if (dut.rvalid && dut.rready) {
            ++r_count;
            if (++requests.front().beats == 8) requests.pop_front();
        }
        if (dut.arvalid && dut.arready) {
            require(!failed && dut.araddr == (uint64_t{picture.slot} << 24) + ar_count * 256 &&
                    dut.arlen == 7 && (ar_count + 1) * 256 <= frame_bytes,
                    "a DDR burst used the wrong presentation surface");
            requests.push_back({ar_count++ * 256, 0, cycle + 13 + cycle % 7});
            if (requests.size() > peak) peak = requests.size();
        }
        if (dut.scaled_valid) {
            verify_tags(dut, picture);
            require(!failed && captured.size() + 2 <= scaled_bytes &&
                    dut.scaled_last == (captured.size() + 2 == scaled_bytes), "scaled payload crossed picture boundaries");
            if (dut.scaled_ready)
                for (unsigned lane = 0; lane < 2; ++lane) {
                    const auto value = uint8_t(dut.scaled_pixels >> (8 * lane));
                    require(value == downscaled(picture.frame, captured.size()), "a displayed 1080p sample differs");
                    captured.push_back(value);
                }
        }
        if (dut.done_valid) {
            verify_tags(dut, picture);
            require(dut.done_error == failed && requests.empty() && r_count == (failed ? 0 : frame_bytes / 32) &&
                    captured.size() == (failed ? 0 : scaled_bytes), "a displayed surface retired without its DDR fence");
            ++report_wait;
            if (dut.done_ready) {
                retired[current++] = cycle + 1;
                ar_count = r_count = report_wait = 0;
            }
        }
        tick(dut);
        if (current != 3) continue;
        dut.eval();
        require(peak == 4 && dut.init_ready, "the test did not exercise all read credits or retire all display leases");
        for (unsigned i = 0; paths && i < 3; ++i) {
            std::ofstream file(paths[i], std::ios::binary);
            file.write(reinterpret_cast<const char *>(output[i].data()), output[i].size());
            require(bool(file), "could not retain a displayed scaled raster");
        }
        std::cout << (write_fault ? "middle-write-fault" : "display-order") << ' ' << retired[0] << ' '
                  << retired[1] << ' ' << retired[2] << ' ' << peak << '\n';
        return;
    }
    throw std::runtime_error("three-picture display replay exceeded its cycle budget");
}
}

int main(int argc, char **argv) try {
    require(argc == 8, "usage: i420_present_tb MANIFEST NATIVE_AU0 NATIVE_AU1 NATIVE_AU2 DISPLAY0 DISPLAY1 DISPLAY2");
    std::ifstream meta(argv[1]);
    std::array<Original, 3> pictures;
    for (unsigned i = 0; i < pictures.size(); ++i) {
        auto &picture = pictures[i];
        require(bool(meta >> picture.au >> picture.index >> picture.slot >> picture.pts >> picture.dts >> picture.duration) &&
                picture.au == i && picture.index < presentation.size() && presentation[picture.index] == i,
                "fixture is not the original first Sony sequence");
        std::ifstream raster(argv[i + 2], std::ios::binary);
        picture.frame.resize(frame_bytes);
        require(bool(raster.read(reinterpret_cast<char *>(picture.frame.data()), frame_bytes)) && raster.peek() == EOF,
                "fixture did not provide a complete native UHD surface");
    }
    Vavc_uhd_i420_present dut;
    dut.reset = 1;
    dut.init_valid = dut.surface_valid = dut.arready = dut.rvalid = dut.done_ready = dut.scaled_ready = 0;
    tick(dut);
    dut.reset = 0;
    replay(dut, pictures, true, nullptr);
    replay(dut, pictures, false, argv + 5);
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
