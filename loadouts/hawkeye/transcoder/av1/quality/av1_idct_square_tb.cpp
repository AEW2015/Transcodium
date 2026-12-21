#include "Vav1_idct_square.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <random>
#include <stdexcept>

extern "C" {
void av1_inv_txfm2d_add_16x16_c(const int32_t*, uint16_t*, int, uint8_t, int);
void av1_inv_txfm2d_add_32x32_c(const int32_t*, uint16_t*, int, uint8_t, int);
}

static constexpr unsigned size = FDCT_SIZE;
static constexpr unsigned count = size * size;
using Coefficients = std::array<int32_t, count>;
using Samples = std::array<uint16_t, count>;

static void require(bool condition, const char* reason) {
    if (!condition) throw std::runtime_error(reason);
}

static void tick(Vav1_idct_square& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

int main() try {
    Vav1_idct_square dut;
    dut.clk = 0;
    dut.rst = 1;
    dut.eval();
    tick(dut);
    dut.rst = 0;
    std::mt19937 rng(678481);
    unsigned blocks = 0, stalls = 0, peak_no_stall_cycles = 0;
    for (unsigned block = 0; block < 256; ++block) {
        Coefficients coefficients{};
        Samples predictors{};
        for (auto& predictor : predictors) predictor = rng() & 255;
        if (block == 1) coefficients[0] = 524287;
        else if (block == 2) coefficients[0] = -524288;
        else if (block > 2) {
            for (auto& coefficient : coefficients)
                coefficient = rng() % 5 == 0 ? int(rng() % 65536) - 32768 : 0;
        }
        Samples expected = predictors;
        if constexpr (size == 32) av1_inv_txfm2d_add_32x32_c(coefficients.data(), expected.data(), size, 0, 8);
        else av1_inv_txfm2d_add_16x16_c(coefficients.data(), expected.data(), size, 0, 8);

        const bool stalled = block % 2 != 0;
        bool coeff_pending = false, pred_pending = false, output_held = false;
        unsigned sent = 0, received = 0, cycles = 0;
        for (; received < count && cycles < 8192; ++cycles) {
            if (sent < count && (!stalled || rng() % 3 != 0)) coeff_pending = true;
            if (!stalled || rng() % 3 != 0) pred_pending = true;
            dut.coeff_valid = coeff_pending;
            dut.prediction_valid = pred_pending;
            dut.pixel_ready = !stalled || rng() % 3 != 0;
            dut.prediction = 0;
            for (unsigned lane = 0; lane < 4; ++lane) {
                if (coeff_pending) {
                    const unsigned x = sent % size + lane, y = sent / size;
                    dut.dequant[lane] = unsigned(coefficients[x * size + y]) & 0x1fffff;
                }
                dut.prediction |= uint32_t(predictors[received + lane]) << (lane * 8);
            }
            dut.eval();
            require(!output_held || dut.pixel_valid, "inverse DCT dropped a stalled output");
            output_held = dut.pixel_valid && !dut.pixel_ready;
            stalls += output_held;
            if (dut.coeff_valid && dut.coeff_ready) {
                sent += 4;
                coeff_pending = false;
            }
            if (dut.pixel_valid) {
                require(dut.pixel_x == received % size && dut.pixel_y == received / size, "pixel position differs");
                require(dut.pixel_last == (received + 4 == count), "pixel block extent differs");
                for (unsigned lane = 0; lane < 4; ++lane) {
                    const unsigned actual = (dut.pixels >> (8 * lane)) & 255;
                    if (actual != expected[received + lane]) {
                        std::cerr << "block=" << block << " pixel=" << received + lane << " expected="
                                  << expected[received + lane] << " received=" << actual << '\n';
                        throw std::runtime_error("inverse DCT pixel differs from libaom");
                    }
                }
                if (dut.pixel_ready) {
                    require(dut.prediction_ready, "pixel retired without its predictor");
                    received += 4;
                    pred_pending = false;
                }
            }
            tick(dut);
        }
        require(sent == count && received == count, "inverse DCT block timed out");
        if (!stalled) peak_no_stall_cycles = std::max(peak_no_stall_cycles, cycles);
        ++blocks;
    }
    require(stalls > 0, "missing inverse stall coverage");
    std::cout << "idct_size=" << size << " blocks=" << blocks << " checked_pixels=" << blocks * count
              << " peak_no_stall_cycles=" << peak_no_stall_cycles << " output_stalls=" << stalls << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
