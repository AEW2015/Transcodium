#include "Vqoi_encoder.h"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

double sc_time_stamp() { return 0; }

void tick(Vqoi_encoder& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void image(Vqoi_encoder& dut, const std::string& dir, const std::string& fixture,
           unsigned width, unsigned height, bool rgba, bool stalls) {
    const std::string prefix = dir + "/" + fixture;
    std::mt19937 rng(0x12897 + width);
    std::vector<uint32_t> pixels(width * height);
    for (size_t i = 0; i < pixels.size(); ++i)
        pixels[i] = uint32_t(rng());
    // Long run, wrapped DIFF, LUMA, RGB, RGBA, INDEX, and a final run.
    if (fixture == "hd_flat") {
        for (auto& pixel : pixels)
            pixel = 0x132435ff;
    } else if (fixture == "hd_gradient") {
        for (unsigned y = 0; y < height; ++y)
            for (unsigned x = 0; x < width; ++x)
                pixels[y * width + x] = ((x & 255) << 24) | ((y & 255) << 16)
                                        | (((x + y) & 255) << 8) | 255;
    } else if (fixture == "hd_noise" || fixture == "hd_noise_stalled") {
        // The seeded generator above supplies spatially varying RGBA samples.
    } else if (pixels.size() > 150) {
        for (unsigned i = 0; i < 70; ++i)
            pixels[i] = 0x000000ff;
        pixels[70] = 0xff0001ff;
        pixels[71] = 0x0d0a0aff;
        pixels[72] = 0x887766ff;
        pixels[73] = 0xff0001ff;
        pixels[74] = 0xff000100;
        for (size_t i = pixels.size() - 65; i < pixels.size(); ++i)
            pixels[i] = 0xabcdef01;
    } else {
        pixels.front() = 0x000000ff;
    }
    std::ofstream raw(prefix + ".rgba", std::ios::binary);
    for (const auto pixel : pixels) {
        raw.put(char(pixel >> 24));
        raw.put(char(pixel >> 16));
        raw.put(char(pixel >> 8));
        raw.put(rgba ? char(pixel) : char(255));
    }
    raw.close();
    if (!raw)
        throw std::runtime_error("could not write input pixels");

    if (!dut.frame_ready)
        throw std::runtime_error("encoder was busy before new image");
    dut.frame_valid = 1;
    dut.width = width;
    dut.height = height;
    dut.rgba = rgba;
    tick(dut);
    dut.frame_valid = 0;
    std::ofstream encoded(prefix + ".qoi", std::ios::binary);
    size_t input = 0, bytes = 0;
    unsigned clocks = 1;
    bool done = false, offered = false, held = false;
    unsigned held_data = 0, held_last = 0;
    while (!done && clocks < 128 * pixels.size() + 64) {
        offered = input < pixels.size() && (offered || !stalls || rng() % 5 != 0);
        dut.pixel_valid = offered;
        dut.pixel_rgba = offered ? pixels[input] : 0;
        dut.byte_ready = !stalls || rng() % 4 != 0;
        dut.eval();
        if (held && (!dut.byte_valid || dut.byte_data != held_data || dut.byte_last != held_last))
            throw std::runtime_error("stalled output changed");
        held = dut.byte_valid && !dut.byte_ready;
        held_data = dut.byte_data;
        held_last = dut.byte_last;
        if (dut.pixel_ready && dut.pixel_valid) {
            ++input;
            offered = false;
        }
        if (dut.byte_ready && dut.byte_valid) {
            encoded.put(char(dut.byte_data));
            ++bytes;
            done = dut.byte_last;
        }
        tick(dut);
        ++clocks;
    }
    dut.pixel_valid = 0;
    encoded.close();
    if (!done || input != pixels.size() || !encoded || !dut.frame_ready)
        throw std::runtime_error("QOI frame did not finish");
    std::cout << fixture << ',' << width << ',' << height << ',' << rgba << ',' << stalls << ','
              << pixels.size() << ',' << clocks << ',' << bytes << '\n';
}

int main(int argc, char** argv) {
    if (argc < 2 || argc > 3 || (argc == 3 && std::string(argv[2]) != "raster"))
        return 2;
    try {
        Vqoi_encoder dut;
        dut.rst = 1;
        tick(dut);
        dut.rst = 0;
        dut.eval();
        const std::string dir = argv[1];
        std::cout << "fixture,width,height,rgba,stalls,pixels,cycles,encoded_bytes\n";
        if (argc == 3) {
            image(dut, dir, "hd_flat", 1920, 1080, false, false);
            image(dut, dir, "hd_gradient", 1920, 1080, false, false);
            image(dut, dir, "hd_noise", 1920, 1080, true, false);
            image(dut, dir, "hd_noise_stalled", 1920, 1080, true, true);
        } else {
            image(dut, dir, "single", 1, 1, false, false);
            image(dut, dir, "rgb", 33, 17, false, true);
            image(dut, dir, "rgba", 64, 19, true, true);
            image(dut, dir, "rgba_unstalled", 64, 19, true, false);
        }
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
