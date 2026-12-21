#include "Vavc_cabac_context_init.h"

#include <algorithm>
#include <cmath>
#include <iostream>

int main() {
    Vavc_cabac_context_init model;
    unsigned checked = 0;
    for (int m = -128; m <= 127; ++m) {
        model.coeff_m = m & 255;
        for (int q = -64; q <= 63; ++q) {
            model.slice_qpy = q & 127;
            const int scaled = std::floor(m * std::clamp(q, 0, 51) / 16.0);
            for (int n = -128; n <= 127; ++n) {
                model.coeff_n = n & 255;
                model.eval();
                const int pre_ctx = std::clamp(scaled + n, 1, 126);
                const int mps = pre_ctx > 63;
                const int state = mps ? pre_ctx - 64 : 63 - pre_ctx;
                if (model.context_state != state || model.context_mps != mps) {
                    std::cerr << "context mismatch for m=" << m << " n=" << n << " SliceQPY=" << q << '\n';
                    return 1;
                }
                ++checked;
            }
        }
    }
    std::cout << "context initialization matched " << checked << " signed input tuples\n";
    return 0;
}
