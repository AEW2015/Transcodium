#include "Vjpeg_gray_encoder.h"

#include <algorithm>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

double sc_time_stamp() { return 0; }

void require(bool passes, std::string_view message) {
    if (!passes)
        throw std::runtime_error(std::string(message));
}

void tick(Vjpeg_gray_encoder& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

std::vector<uint8_t> image(unsigned width, unsigned height, unsigned frame, std::string_view pattern) {
    std::vector<uint8_t> pixels;
    pixels.reserve(width * height);
    std::mt19937 noise(0x4829a7 + frame);
    for (unsigned y = 0; y < height; ++y) {
        for (unsigned x = 0; x < width; ++x) {
            if (pattern == "flat")
                pixels.push_back(173);
            else if (pattern == "noise")
                pixels.push_back(uint8_t(noise()));
            else {
                const unsigned band = ((x + 7 * frame) / 17 + y / 11) & 1;
                const unsigned edge = ((y + 13 * frame) / 23) % 3 == 0 ? 13 : 0;
                pixels.push_back(uint8_t(2 * x + 3 * y + band * 61 + edge));
            }
        }
    }
    return pixels;
}

std::vector<uint8_t> blocks(const std::vector<uint8_t>& raster, unsigned width, unsigned height) {
    std::vector<uint8_t> ordered;
    ordered.reserve(((width + 7) / 8) * ((height + 7) / 8) * 64);
    for (unsigned y = 0; y < height; y += 8)
        for (unsigned x = 0; x < width; x += 8)
            for (unsigned row = 0; row < 8; ++row)
                for (unsigned column = 0; column < 8; ++column)
                    ordered.push_back(raster[std::min(height - 1, y + row) * width
                                             + std::min(width - 1, x + column)]);
    return ordered;
}

struct Encoding {
    std::vector<uint8_t> bytes;
    uint64_t cycles;
};

Encoding encode(Vjpeg_gray_encoder& dut, unsigned width, unsigned height, unsigned qshift,
                const std::vector<uint8_t>& pixels, bool stalls) {
    require(dut.frame_ready, "frame boundary did not retire");
    dut.width = width;
    dut.height = height;
    dut.quant_shift = qshift;
    dut.frame_valid = 1;
    tick(dut);
    dut.frame_valid = 0;
    Encoding result{{}, 1};
    size_t supplied = 0;
    bool offered = false, held = false, done = false;
    unsigned held_byte = 0, held_last = 0;
    do {
        offered = supplied < pixels.size() && (offered || !stalls || result.cycles % 7 != 0);
        dut.sample_valid = offered;
        dut.sample = offered ? pixels[supplied] : 0;
        dut.byte_ready = !stalls || result.cycles % 5 != 0;
        dut.eval();
        require(!dut.frame_error, "valid descriptor rejected");
        if (held)
            require(dut.byte_valid && dut.byte_data == held_byte && dut.byte_last == held_last,
                    "held output changed during backpressure");
        held = dut.byte_valid && !dut.byte_ready;
        held_byte = dut.byte_data;
        held_last = dut.byte_last;
        if (dut.sample_ready && dut.sample_valid) {
            ++supplied;
            offered = false;
        }
        if (dut.byte_ready && dut.byte_valid) {
            result.bytes.push_back(dut.byte_data);
            done = dut.byte_last;
        }
        tick(dut);
        ++result.cycles;
        require(result.cycles < 4000 + 40 * pixels.size(), "JPEG frame timed out");
    } while (!done);
    dut.sample_valid = 0;
    require(supplied == pixels.size(), "incorrect number of input samples consumed");
    require(result.bytes.size() > 308 && result.bytes[0] == 0xff && result.bytes[1] == 0xd8 &&
            result.bytes[result.bytes.size() - 2] == 0xff && result.bytes.back() == 0xd9,
            "JPEG markers are missing");
    require(dut.frame_ready, "no ready after EOI");
    return result;
}

void replay(Vjpeg_gray_encoder& dut, const std::string& directory, const std::string& name,
            std::string_view pattern, unsigned width, unsigned height, unsigned frames,
            unsigned qshift, bool stalls) {
    std::ofstream raw(directory + "/" + name + ".gray", std::ios::binary);
    std::ofstream jpeg(directory + "/" + name + ".mjpg", std::ios::binary);
    for (unsigned frame = 0; frame < frames; ++frame) {
        const auto raster = image(width, height, frame, pattern);
        const auto compressed = encode(dut, width, height, qshift, blocks(raster, width, height), stalls);
        raw.write(reinterpret_cast<const char*>(raster.data()), raster.size());
        jpeg.write(reinterpret_cast<const char*>(compressed.bytes.data()), compressed.bytes.size());
        std::cout << name << ',' << frame << ',' << width << ',' << height << ',' << qshift << ','
                  << stalls << ',' << raster.size() << ',' << compressed.cycles << ','
                  << compressed.bytes.size() << '\n';
    }
    raw.close();
    jpeg.close();
    require(bool(raw) && bool(jpeg), "could not write JPEG fixtures");
}

int main(int argc, char** argv) {
    if (argc != 3 || (std::string_view(argv[2]) != "full" && std::string_view(argv[2]) != "quick"))
        return 2;
    try {
        Vjpeg_gray_encoder dut;
        dut.rst = 1;
        tick(dut);
        dut.rst = 0;
        dut.eval();
        dut.width = 0;
        dut.height = 32;
        dut.frame_valid = 1;
        tick(dut);
        require(dut.frame_error && dut.frame_ready && !dut.byte_valid, "zero width was not rejected");
        dut.frame_valid = 0;
        tick(dut);
        const std::string directory = argv[1];
        std::cout << "fixture,frame,width,height,quant_shift,stalls,pixels,cycles,encoded_bytes\n";
        replay(dut, directory, "flat", "flat", 16, 16, 1, 0, false);
        replay(dut, directory, "odd_crop", "chart", 17, 19, 1, 1, true);
        replay(dut, directory, "tone_q1", "chart", 128, 96, 1, 0, false);
        replay(dut, directory, "tone_q8", "chart", 128, 96, 1, 3, false);
        replay(dut, directory, "tone_q32", "chart", 128, 96, 1, 5, false);
        replay(dut, directory, "noise", "noise", 128, 96, 1, 1, true);
        replay(dut, directory, "mjpeg", "chart", 320, 240, 3, 2, true);
        if (std::string_view(argv[2]) == "full")
            replay(dut, directory, "hd", "chart", 1920, 1080, 1, 2, false);
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
