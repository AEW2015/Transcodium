#include "Vavc_cabac_i_pred.h"
#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>

namespace {
void check(bool condition, const char *message) {
    if (!condition)
        throw std::runtime_error(message);
}

class Test {
    Vavc_cabac_i_pred dut;

    void clock() {
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
    }

    void bin(unsigned index, bool value) {
        check(dut.lookup_valid && dut.lookup_index == index, "unexpected prediction context request");
        clock();
        check(dut.lookup_valid && dut.lookup_index == index, "prediction context changed under stall");
        dut.lookup_ready = 1;
        clock();
        dut.lookup_ready = 0;
        check(dut.context_ready, "lookup response did not become ready");
        dut.context_valid = 1;
        dut.context_state = 42;
        dut.context_mps = 1;
        clock();
        dut.context_valid = 0;
        check(dut.cmd_valid && dut.cmd_mode == 0 && dut.cmd_state == 42 && dut.cmd_mps,
              "wrong CABAC prediction decision request");
        dut.cmd_ready = 1;
        clock();
        dut.cmd_ready = 0;
        check(dut.rsp_ready, "CABAC prediction response was not requested");
        dut.rsp_valid = 1;
        dut.rsp_context_valid = 1;
        dut.rsp_bin = value;
        dut.rsp_state = 23;
        dut.rsp_mps = 0;
        clock();
        dut.rsp_valid = 0;
        for (unsigned stall = 0; stall < 3; ++stall) {
            check(dut.update_valid && !dut.lookup_valid && !dut.cmd_valid && dut.update_index == index &&
                  dut.update_state == 23 && !dut.update_mps, "wrong prediction context update under stall");
            clock();
        }
        dut.update_ready = 1;
        clock();
        dut.update_ready = 0;
    }

public:
    Test() {
        dut.rst = 1;
        dut.mb_valid = 0;
        dut.lookup_ready = 0;
        dut.context_valid = 0;
        dut.update_ready = 0;
        dut.cmd_ready = 0;
        dut.rsp_valid = 0;
        dut.rsp_error = 0;
        dut.result_ready = 0;
        clock();
        dut.rst = 0;
        dut.eval();
    }

    void run(unsigned type, bool tx8, bool left, bool top, unsigned chroma) {
        static constexpr std::array<unsigned, 16> order{0, 1, 4, 5, 2, 3, 6, 7, 8, 9, 12, 13, 10, 11, 14, 15};
        static constexpr std::array<unsigned, 4> left_modes{0, 5, 1, 3}, top_modes{1, 3, 0, 6};
        const auto pack = [](const std::array<unsigned, 4> &mode) {
            return mode[0] | (mode[1] << 4) | (mode[2] << 8) | (mode[3] << 12);
        };
        check(dut.mb_ready, "prediction controller busy at admission");
        dut.mb_address = 240;
        dut.mb_type = type;
        dut.mb_transform_8x8 = tx8;
        dut.left_available = left;
        dut.top_available = top;
        dut.left_luma_modes = pack(left_modes);
        dut.top_luma_modes = pack(top_modes);
        dut.left_nonzero_chroma = 1;
        dut.top_nonzero_chroma = 1;
        dut.mb_valid = 1;
        clock();
        dut.mb_valid = 0;
        dut.left_available = !left;
        dut.top_available = !top;

        std::array<unsigned, 16> raster{};
        if (type == 0) {
            const unsigned size = tx8 ? 2 : 1;
            const unsigned count = tx8 ? 4 : 16;
            for (unsigned index = 0; index < count; ++index) {
                const unsigned position = tx8 ? (2 * (index & 1) + 8 * (index >> 1)) : order[index];
                const unsigned x = position % 4, y = position / 4;
                const unsigned before = x == 0 ? left_modes[y] : raster[position - 1];
                const unsigned above = y == 0 ? top_modes[x] : raster[position - 4];
                const unsigned predicted = ((!x && !left) || (!y && !top)) ? 2 : std::min(before, above);
                const unsigned desired = index % 3 ? ((index + chroma + 3) % 9) : predicted;
                bin(68, desired == predicted);
                if (desired != predicted) {
                    const unsigned rem = desired - (desired > predicted);
                    for (unsigned bit = 0; bit < 3; ++bit)
                        bin(69, (rem >> bit) & 1);
                }
                for (unsigned row = 0; row < size; ++row)
                    for (unsigned column = 0; column < size; ++column)
                        raster[position + 4 * row + column] = desired;
            }
        }
        if (type < 25) {
            bin(64 + left + top, chroma != 0);
            if (chroma) {
                bin(67, chroma > 1);
                if (chroma > 1)
                    bin(67, chroma == 3);
            }
        }
        uint64_t packed = 0;
        for (unsigned index = 0; index < raster.size(); ++index)
            packed |= uint64_t(raster[index]) << (4 * index);
        for (unsigned stall = 0; stall < 3; ++stall) {
            check(dut.result_valid && dut.result_error == (type >= 25) && dut.result_address == 240 &&
                  dut.result_luma_modes_valid == (type == 0) && dut.result_luma_modes == packed &&
                  dut.result_chroma_mode == chroma, "wrong prediction result under stall");
            clock();
        }
        dut.result_ready = 1;
        clock();
        dut.result_ready = 0;
        check(dut.mb_ready && !dut.result_valid, "prediction result did not retire once");
    }
};
}

int main() {
    try {
        Test test;
        for (bool tx8 : {false, true})
            for (bool left : {false, true})
                for (bool top : {false, true})
                    for (unsigned chroma = 0; chroma < 4; ++chroma)
                        test.run(0, tx8, left, top, chroma);
        for (unsigned chroma = 0; chroma < 4; ++chroma)
            test.run(19, false, true, true, chroma);
        test.run(25, false, false, false, 0);
        std::cout << "PASS 37 directed intra prediction cases\n";
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
