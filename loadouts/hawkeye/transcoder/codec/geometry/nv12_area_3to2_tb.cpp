#include "Vnv12_area_3to2.h"

#include <algorithm>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

#ifndef TEST_WIDTH
#define TEST_WIDTH 3840
#define TEST_HEIGHT 2160
#endif

constexpr unsigned width = TEST_WIDTH, height = TEST_HEIGHT;
constexpr unsigned out_width = width * 2 / 3, out_height = height * 2 / 3;

void check(bool condition, const char* message) {
    if (!condition)
        throw std::runtime_error(message);
}

unsigned overlap(unsigned destination, unsigned source) {
    return std::min(3 * (destination + 1), 2 * (source + 1)) -
           std::max(3 * destination, 2 * source);
}

void scale_plane(const uint8_t* input, uint8_t* output, unsigned rows, unsigned components) {
    for (unsigned y = 0; y < rows * 2 / 3; y++) {
        for (unsigned x = 0; x < out_width / components; x++) {
            for (unsigned c = 0; c < components; c++) {
                unsigned sum = 4;
                for (unsigned sy = y * 3 / 2; sy < ((y + 1) * 3 + 1) / 2; sy++) {
                    for (unsigned sx = x * 3 / 2; sx < ((x + 1) * 3 + 1) / 2; sx++)
                        sum += input[sy * width + sx * components + c] * overlap(y, sy) * overlap(x, sx);
                }
                output[y * out_width + x * components + c] = sum / 9;
            }
        }
    }
}

void edge(Vnv12_area_3to2& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void reset(Vnv12_area_3to2& dut) {
    dut.clk = 0;
    dut.rst = 1;
    dut.in_valid = 0;
    dut.out_ready = 1;
    edge(dut);
    dut.rst = 0;
    dut.eval();
}

unsigned replay(Vnv12_area_3to2& dut, unsigned frames, bool stall, std::ostream* capture = nullptr) {
    constexpr unsigned input_frame = width * height * 3 / 2;
    constexpr unsigned output_frame = out_width * out_height * 3 / 2;
    std::vector<uint8_t> input(frames * input_frame), output(frames * output_frame);
    uint32_t pattern = 0xb12f986e;
    for (auto& sample : input) {
        pattern = pattern * 1664525 + 1013904223;
        sample = pattern >> 24;
    }
    for (unsigned index = 0; index < frames; index++) {
        const uint8_t* source = input.data() + index * input_frame;
        uint8_t* target = output.data() + index * output_frame;
        scale_plane(source, target, height, 1);
        scale_plane(source + width * height, target + out_width * out_height, height / 2, 2);
    }

    unsigned sent = 0, received = 0, cycles = 0;
    while (received < output.size()) {
        check(cycles < input.size(), "scaler timed out");
        dut.in_valid = sent < input.size() && (!stall || cycles % 13 != 0);
        dut.out_ready = !stall || cycles % 11 > 2;
        if (dut.in_valid) {
            dut.in_last = sent % input_frame == input_frame - 12;
            for (unsigned word = 0; word < 3; word++) {
                dut.in_data[word] = 0;
                for (unsigned lane = 0; lane < 4; lane++)
                    dut.in_data[word] |= uint32_t(input[sent + 4 * word + lane]) << (8 * lane);
            }
        }
        dut.eval();
        if (dut.in_valid && dut.in_ready)
            sent += 12;
        if (dut.out_valid && dut.out_ready) {
            check(bool(dut.out_uv) == (received % output_frame >= out_width * out_height), "wrong chroma phase");
            check(bool(dut.out_eol) == (received % out_width == out_width - 8), "wrong end of line");
            check(bool(dut.out_last) == (received % output_frame == output_frame - 8), "wrong end of frame");
            for (unsigned lane = 0; lane < 8; lane++) {
                uint8_t value = dut.out_data >> (8 * lane);
                check(value == output[received + lane], "wrong filtered sample");
                if (capture)
                    capture->put(char(value));
            }
            received += 8;
        }
        check(!dut.error, "unexpected framing error");
        edge(dut);
        cycles++;
    }
    check(sent == input.size(), "output completed before all input arrived");
    check(!dut.out_valid, "extra output after final group");
    return cycles;
}

int main(int argc, const char** argv) {
    check(argc <= 2, "supply at most one NV12 capture path");
    Vnv12_area_3to2 dut;
    reset(dut);
    std::cout << "Unstalled cycles per frame " << replay(dut, 1, false) << '\n';
    std::cout << "Stalled cycles for two consecutive frames " << replay(dut, 2, true) << '\n';
    dut.in_valid = 1;
    dut.in_last = 1;
    dut.eval();
    edge(dut);
    check(dut.error && !dut.in_ready, "early end of frame did not stop admission");
    reset(dut);
    replay(dut, 1, true);
    if (argc == 2) {
        std::ofstream capture(argv[1], std::ios::binary);
        check(capture.good(), "could not open the NV12 capture");
        replay(dut, 6, false, &capture);
        capture.close();
        check(capture.good(), "could not write the NV12 capture");
    }
    std::cout << width << 'x' << height << " to " << out_width << 'x' << out_height << " exact NV12 PASS\n";
}
