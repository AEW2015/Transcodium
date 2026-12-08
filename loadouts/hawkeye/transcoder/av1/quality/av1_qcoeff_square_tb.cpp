#include "Vav1_qcoeff_square.h"

#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <random>
#include <stdexcept>
#include <vector>

extern "C" {
int16_t av1_dc_quant_QTX(int qindex, int delta, int bit_depth);
int16_t av1_ac_quant_QTX(int qindex, int delta, int bit_depth);
}

struct Input {
    unsigned x, y, dc, ac;
    bool last;
    std::array<int, 4> coeff;
};

static void require(bool condition, const char* reason) {
    if (!condition) throw std::runtime_error(reason);
}

static int signed_value(unsigned bits) {
    return int(bits) - ((bits & 0x100000) ? 0x200000 : 0);
}

static int divisor(const Input& input, unsigned lane) {
    return lane == 0 && input.x == 0 && input.y == 0 ? av1_dc_quant_QTX(input.dc, 0, 8) :
                                                      av1_ac_quant_QTX(input.ac, 0, 8);
}

static void tick(Vav1_qcoeff_square& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static std::vector<Input> vectors() {
    std::vector<Input> result;
    std::mt19937 rng(105833);
    for (unsigned dc = 0; dc < 256; ++dc) {
        for (unsigned trial = 0; trial < 32; ++trial) {
            Input input{trial % 2 == 0 ? 0u : 4 * (trial % 8), trial % 2 == 0 ? 0u : trial,
                        dc, (dc + trial * 89) % 256, trial == 31, {}};
            for (unsigned lane = 0; lane < 4; ++lane) {
                const int step = divisor(input, lane);
                if (trial == 0) input.coeff[lane] = (lane & 1) ? -524288 : 524287;
                else if (trial < 8) input.coeff[lane] = int(trial) * step - int(lane);
                else input.coeff[lane] = int(rng() % 1048576) - 524288;
            }
            result.push_back(input);
        }
    }
    return result;
}

int main() try {
    Vav1_qcoeff_square dut;
    dut.rst = 1;
    dut.clk = 0;
    dut.eval();
    tick(dut);
    dut.rst = 0;
    const auto input = vectors();
    std::deque<Input> outstanding;
    std::mt19937 rng(17104);
    size_t next = 0;
    unsigned cycles = 0, checked = 0, held_cycles = 0, overlaps = 0;
    bool offered = false, held = false;
    while (next < input.size() || !outstanding.empty()) {
        require(++cycles < 100000, "quantizer timed out");
        if (next < input.size() && rng() % 5 != 0) offered = true;
        dut.in_valid = offered;
        if (offered) {
            const Input& row = input[next];
            dut.in_x = row.x;
            dut.in_y = row.y;
            dut.in_last = row.last;
            dut.dc_qindex = row.dc;
            dut.ac_qindex = row.ac;
            for (unsigned lane = 0; lane < 4; ++lane) dut.in_coeff[lane] = row.coeff[lane] & 0xfffff;
        }
        dut.out_ready = rng() % 3 != 0;
        dut.eval();
        require(!held || dut.out_valid, "quantizer dropped a held beat");
        held = dut.out_valid && !dut.out_ready;
        held_cycles += held;
        if (dut.out_valid) {
            require(!outstanding.empty(), "unsolicited quantizer beat");
            const Input& row = outstanding.front();
            require(dut.out_x == row.x && dut.out_y == row.y && dut.out_last == row.last, "quantizer tag mismatch");
            for (unsigned lane = 0; lane < 4; ++lane) {
                const int step = divisor(row, lane);
                const int input_value = row.coeff[lane];
                const int sign = input_value < 0 ? -1 : 1;
                const int quotient = ((std::abs(input_value) << QUANT_SCALE) + step / 2) / step;
                const int dequant = quotient * step >> QUANT_SCALE;
                require(signed_value(dut.out_level[lane]) == sign * quotient, "incorrect quantized level");
                require(signed_value(dut.out_dequant[lane]) == sign * dequant, "incorrect dequantized coefficient");
            }
            if (dut.out_ready) {
                checked += 4;
                outstanding.pop_front();
            }
        }
        if (offered && dut.in_ready) {
            overlaps += dut.out_valid && dut.out_ready;
            outstanding.push_back(input[next++]);
            offered = false;
        }
        tick(dut);
    }
    require(held_cycles > 0 && overlaps > 0, "missing quantizer stall or streaming coverage");
    std::cout << "quant_scale=" << QUANT_SCALE << " coefficients=" << checked << " held_cycles=" << held_cycles
              << " input_output_overlaps=" << overlaps << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
