#include "Vjpegls_gray_encoder.h"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

double sc_time_stamp() { return 0; }

void require(bool condition, std::string_view message) {
    if (!condition)
        throw std::runtime_error(std::string(message));
}

void tick(Vjpegls_gray_encoder& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void write(const std::string& path, const std::vector<uint8_t>& bytes) {
    std::ofstream out(path, std::ios::binary);
    out.write(reinterpret_cast<const char*>(bytes.data()), bytes.size());
    out.close();
    require(bool(out), "unable to write codec fixture");
}

void replay(Vjpegls_gray_encoder& dut, const std::string& dir, const std::string& name,
            unsigned width, unsigned height, bool stalls, unsigned mode, unsigned seed = 0x62b9c6) {
    std::mt19937 noise(seed);
    std::vector<uint8_t> raster;
    for (unsigned y = 0; y < height; ++y)
        for (unsigned x = 0; x < width; ++x) {
            unsigned value;
            switch (mode) {
            case 0: value = 0; break;
            case 1: value = 173; break;
            case 2: value = (y % 5) * 60; break;
            case 3: value = ((x / 11 + y / 4) % 2) * 255; break;
            case 4: value = (x * 2 + y * 3 + 13 * ((x / 29 + y / 13) % 5)) % 256; break;
            default: value = noise() & 255; break;
            }
            raster.push_back(value);
        }

    require(dut.frame_ready, "JPEG-LS frame slot did not retire");
    dut.width = width;
    dut.height = height;
    dut.frame_valid = 1;
    tick(dut);
    dut.frame_valid = 0;
    bool done = false, held = false, offered = false;
    unsigned held_byte = 0, held_last = 0, supplied = 0;
    uint64_t cycles = 1;
    std::vector<uint8_t> compressed;
    while (!done) {
        offered = supplied < raster.size() && (offered || !stalls || cycles % 7 != 0);
        dut.sample_valid = offered;
        dut.sample = offered ? raster[supplied] : 0;
        dut.byte_ready = !stalls || cycles % 5 != 0;
        dut.eval();
        require(!dut.frame_error, "valid JPEG-LS descriptor rejected");
        if (held)
            require(dut.byte_valid && dut.byte_data == held_byte && dut.byte_last == held_last,
                    "stalled compressed byte changed");
        held = dut.byte_valid && !dut.byte_ready;
        held_byte = dut.byte_data;
        held_last = dut.byte_last;
        if (dut.sample_valid && dut.sample_ready) {
            offered = false;
            ++supplied;
        }
        if (dut.byte_valid && dut.byte_ready) {
            compressed.push_back(dut.byte_data);
            done = dut.byte_last;
        }
        tick(dut);
        require(++cycles < 2000 + 24 * raster.size(), "JPEG-LS image timed out");
    }
    dut.sample_valid = 0;
    require(supplied == raster.size() && dut.frame_ready, "incorrect JPEG-LS sample count");
    require(compressed.size() > 27 && compressed[0] == 255 && compressed[1] == 216 &&
            compressed[2] == 255 && compressed[3] == 247 &&
            compressed[compressed.size() - 2] == 255 && compressed.back() == 217,
            "invalid JPEG-LS frame markers");
    write(dir + "/" + name + ".gray", raster);
    write(dir + "/" + name + ".jls", compressed);
    unsigned stuffed = 0;
    for (size_t i = 25; i + 2 < compressed.size(); ++i)
        if (compressed[i] == 255) {
            if (compressed[i + 1] >= 128)
                throw std::runtime_error(name + ": missing stuffed bit after FF at " + std::to_string(i));
            ++stuffed;
        }
    std::cout << name << ',' << width << ',' << height << ',' << stalls << ','
              << raster.size() << ',' << cycles << ',' << compressed.size()
              << ',' << stuffed << '\n';
}

int main(int argc, char** argv) {
    if (argc != 3 || (std::string_view(argv[2]) != "full" && std::string_view(argv[2]) != "quick"))
        return 2;
    try {
        Vjpegls_gray_encoder dut;
        dut.rst = 1;
        tick(dut);
        dut.rst = 0;
        dut.eval();
        dut.frame_valid = 1;
        dut.width = 0;
        dut.height = 1;
        tick(dut);
        require(dut.frame_error && dut.frame_ready && !dut.byte_valid, "invalid width accepted");
        dut.frame_valid = 0;
        tick(dut);
        std::cout << "fixture,width,height,stalls,pixels,cycles,encoded_bytes,stuffed_bits\n";
        const std::string path = argv[1];
        replay(dut, path, "zero_1x1", 1, 1, false, 0);
        replay(dut, path, "column", 1, 37, true, 2);
        replay(dut, path, "constant_run", 257, 19, false, 1);
        replay(dut, path, "horizontal_runs", 73, 23, true, 2);
        replay(dut, path, "run_interruptions", 64, 29, false, 3);
        replay(dut, path, "chart", 129, 97, true, 4);
        replay(dut, path, "noise", 97, 75, true, 5);
        if (std::string_view(argv[2]) == "full") {
            replay(dut, path, "hd_chart", 1920, 1080, false, 4);
            replay(dut, path, "hd_noise", 1920, 1080, true, 5);
        }
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
