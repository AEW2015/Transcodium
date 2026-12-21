#include "Vavc_cabac_i_cbp_qp.h"
#include <iostream>
#include <stdexcept>

namespace {
void check(bool condition, const char *message) {
    if (!condition)
        throw std::runtime_error(message);
}

class Test {
    Vavc_cabac_i_cbp_qp dut;

    void clock() {
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
    }

    void bin(unsigned index, bool value) {
        check(dut.lookup_valid && dut.lookup_index == index, "unexpected CBP/QP lookup");
        clock();
        check(dut.lookup_valid && dut.lookup_index == index, "CBP/QP lookup changed under stall");
        dut.lookup_ready = 1;
        clock();
        dut.lookup_ready = 0;
        check(dut.context_ready, "missing CBP/QP context response handshake");
        dut.context_valid = 1;
        dut.context_state = 39;
        dut.context_mps = 1;
        clock();
        dut.context_valid = 0;
        check(dut.cmd_valid && dut.cmd_mode == 0 && dut.cmd_state == 39 && dut.cmd_mps,
              "wrong arithmetic decision for CBP/QP");
        dut.cmd_ready = 1;
        clock();
        dut.cmd_ready = 0;
        check(dut.rsp_ready, "missing arithmetic response handshake");
        dut.rsp_valid = 1;
        dut.rsp_bin = value;
        dut.rsp_context_valid = 1;
        dut.rsp_state = 23;
        dut.rsp_mps = 0;
        clock();
        dut.rsp_valid = 0;
        check(dut.update_valid && !dut.lookup_valid && dut.update_index == index && dut.update_state == 23 &&
              !dut.update_mps, "wrong CBP/QP context update");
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

    void run(unsigned type, unsigned luma, unsigned chroma, unsigned previous_qp, bool previous_delta,
             unsigned unary, unsigned neighbors) {
        check(dut.mb_ready, "CBP/QP controller busy at admission");
        const bool left = neighbors & 1, top = neighbors & 2;
        const bool left_pcm = neighbors & 4, top_pcm = neighbors & 8;
        dut.mb_address = 3840;
        dut.mb_type = type;
        dut.mb_i16_cbp_luma = luma;
        dut.mb_i16_cbp_chroma = chroma;
        dut.previous_qp_y = previous_qp;
        dut.previous_delta_nonzero = previous_delta;
        dut.left_available = left;
        dut.top_available = top;
        dut.left_pcm = left_pcm;
        dut.top_pcm = top_pcm;
        dut.left_luma_right_edge = 1;
        dut.top_luma_bottom_edge = 2;
        dut.left_cbp_chroma = 0;
        dut.top_cbp_chroma = 1;
        dut.mb_valid = 1;
        clock();
        dut.mb_valid = 0;

        if (type == 0) {
            const auto bit = [luma](unsigned at) { return bool((luma >> at) & 1); };
            bin(73 + 2 * (top && !top_pcm), bit(0));
            bin(73 + !bit(0), bit(1));
            bin(73 + (left && !left_pcm) + 2 * !bit(0), bit(2));
            bin(73 + !bit(2) + 2 * !bit(1), bit(3));
            bin(77 + (left && left_pcm) + 2 * top, chroma != 0);
            if (chroma)
                bin(81 + (left && left_pcm) + 2 * (top && top_pcm), chroma == 2);
        }
        const bool present = type < 25 && (type != 0 || luma != 0 || chroma != 0);
        if (present) {
            bin(60 + previous_delta, unary != 0);
            for (unsigned count = 1; count <= unary && count <= 52; ++count)
                bin(count == 1 ? 62 : 63, count < unary);
        }
        const bool error = type >= 25 || (present && (unary == 51 || unary > 52));
        const int delta = unary & 1 ? int(unary + 1) / 2 : -int(unary) / 2;
        const int wrapped = (int(previous_qp) + (present ? delta : 0) + 52) % 52;
        for (unsigned stall = 0; stall < 4; ++stall) {
            check(dut.result_valid && dut.result_error == error && dut.result_address == 3840,
                  "wrong CBP/QP status under result stall");
            if (!error) {
                const int actual_delta = dut.result_qp_delta & 64 ? int(dut.result_qp_delta) - 128 : dut.result_qp_delta;
                check(dut.result_cbp_luma == luma && dut.result_cbp_chroma == chroma &&
                      dut.result_delta_present == present && dut.result_qp_y == wrapped &&
                      actual_delta == (present ? delta : 0), "wrong CBP, signed delta or wrapped QPY");
            }
            clock();
        }
        dut.result_ready = 1;
        clock();
        dut.result_ready = 0;
        check(dut.mb_ready && !dut.result_valid, "CBP/QP did not retire once");
    }
};
}

int main() {
    try {
        Test test;
        for (unsigned neighbors = 0; neighbors < 16; ++neighbors)
            for (unsigned luma = 0; luma < 16; ++luma)
                for (unsigned chroma = 0; chroma < 3; ++chroma)
                    test.run(0, luma, chroma, 40, false, (luma + chroma) % 9, neighbors);
        for (unsigned unary : {0, 1, 2, 49, 50, 51, 52, 53}) {
            test.run(1, 0, 0, 51, true, unary, 0);
            test.run(24, 15, 2, 0, false, unary, 0);
        }
        test.run(25, 0, 0, 6, false, 0, 0);
        std::cout << "PASS 785 directed CBP/QP cases\n";
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
