#include "Vpng_stream_encoder.h"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

double sc_time_stamp() { return 0.0; }

static void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

static void tick(Vpng_stream_encoder& dut) {
    dut.clk = 0;
    dut.eval();
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static void write(const std::string& path, const std::vector<uint8_t>& bytes) {
    std::ofstream output(path, std::ios::binary);
    output.write(reinterpret_cast<const char*>(bytes.data()), bytes.size());
    require(output.good(), "could not write PNG fixture");
}

enum class Pattern { Solid, Chart, Noise, Runs };

static void replay(Vpng_stream_encoder& dut, const std::string& dir, const std::string& name,
                   unsigned width, unsigned height, unsigned channels, bool filter, bool stalls,
                   Pattern pattern) {
    std::mt19937 noise(7591);
    std::vector<uint8_t> raster;
    for (unsigned y = 0; y < height; ++y) {
        for (unsigned x = 0; x < width; ++x) {
            for (unsigned c = 0; c < channels; ++c) {
                switch (pattern) {
                case Pattern::Solid: raster.push_back(127); break;
                case Pattern::Chart:
                    raster.push_back(10 + c * 31 + 2 * x + 3 * y + 7 * ((x / 29 + y / 13) % 5));
                    break;
                case Pattern::Noise: raster.push_back(noise()); break;
                case Pattern::Runs: {
                    const unsigned position = x * channels + c;
                    const unsigned run = 2 + y;
                    raster.push_back((position / run) * 17 + y);
                    break;
                }
                }
            }
        }
    }

    dut.width = width;
    dut.height = height;
    dut.sub_filter = filter;
    dut.start_valid = 1;
    dut.eval();
    require(dut.start_ready, "PNG descriptor slot did not retire");
    tick(dut);
    dut.start_valid = 0;
    bool held = false, offered = false, done = false;
    unsigned held_data = 0, held_last = 0;
    size_t supplied = 0;
    uint64_t cycles = 1, first_byte_cycle = 0, output_wait = 0;
    std::vector<uint8_t> compressed;
    while (!done) {
        offered = supplied < raster.size() && (offered || !stalls || cycles % 9 > 1);
        dut.pixel_valid = offered;
        dut.pixel_data = offered ? raster[supplied] : 0;
        dut.out_ready = !stalls || cycles % 13 > 4;
        dut.eval();
        if (held)
            require(dut.out_valid && dut.out_data == held_data && dut.out_last == held_last,
                    "PNG output changed under backpressure");
        held = dut.out_valid && !dut.out_ready;
        held_data = dut.out_data;
        held_last = dut.out_last;
        output_wait += held;
        if (dut.pixel_valid && dut.pixel_ready) {
            ++supplied;
            offered = false;
        }
        if (dut.out_valid && dut.out_ready) {
            if (compressed.empty()) first_byte_cycle = cycles;
            compressed.push_back(dut.out_data);
            done = dut.out_last;
        }
        tick(dut);
        require(++cycles < 1200 + 18 * raster.size(), "PNG encoder stalled");
    }
    require(supplied == raster.size(), "PNG consumed an incorrect raster length");
    dut.pixel_valid = 0;
    dut.eval();
    require(!dut.out_valid && dut.start_ready, "PNG descriptor failed to retire");
    write(dir + "/" + name + ".raw", raster);
    write(dir + "/" + name + ".png", compressed);
    std::cout << name << ',' << width << ',' << height << ',' << filter << ',' << stalls << ','
              << cycles << ',' << first_byte_cycle << ',' << output_wait << ','
              << raster.size() << ',' << compressed.size() << '\n';
}

int main(int argc, char** argv) {
    if (argc != 4) return 2;
    try {
        Vpng_stream_encoder dut;
        const unsigned channels = std::stoul(argv[2]);
        const std::string_view scope = argv[3];
        require(channels == 1 || channels == 3 || channels == 4, "unsupported fixture channel count");
        require(scope == "quick" || scope == "full", "invalid fixture scope");
        dut.rst = 1;
        tick(dut);
        dut.rst = 0;
        dut.start_valid = 1;
        dut.width = 0;
        dut.height = 1;
        tick(dut);
        require(!dut.start_ready && !dut.out_valid, "invalid PNG dimensions accepted");
        dut.start_valid = 0;
        std::cout << "fixture,width,height,sub_filter,stalls,cycles,first_byte_cycle,"
                     "stalled_output_cycles,raw_bytes,encoded_bytes\n";
        const std::string path = argv[1];
        replay(dut, path, "single", 1, 1, channels, true, true, Pattern::Solid);
        replay(dut, path, "runs", 523, 30, channels, false, true, Pattern::Runs);
        replay(dut, path, "wide_constant", 1021, 7, channels, false, false, Pattern::Solid);
        replay(dut, path, "chart_none", 91, 73, channels, false, false, Pattern::Chart);
        replay(dut, path, "chart_sub", 91, 73, channels, true, true, Pattern::Chart);
        replay(dut, path, "noise", 117, 121, channels, true, true, Pattern::Noise);
        if (scope == "full") {
            replay(dut, path, "hd_chart_none", 1920, 1080, channels, false, false, Pattern::Chart);
            replay(dut, path, "hd_chart_sub", 1920, 1080, channels, true, false, Pattern::Chart);
            replay(dut, path, "hd_noise", 1920, 1080, channels, true, true, Pattern::Noise);
        }
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
