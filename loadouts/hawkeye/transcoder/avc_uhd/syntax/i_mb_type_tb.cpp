#include "Vavc_cabac_i_mb_type.h"
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {
void check(bool condition, const char *message) {
    if (!condition)
        throw std::runtime_error(message);
}

struct Bin {
    unsigned context;
    bool value;
    bool terminate = false;
};

class Test {
    Vavc_cabac_i_mb_type dut;

    void clock() {
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
    }

    void feed_bin(Bin bin, bool bad = false) {
        const unsigned state = (bin.context + 19) & 63;
        const bool mps = bin.context & 1;
        if (!bin.terminate) {
            for (unsigned wait = 0; wait < 3; ++wait) {
                check(dut.lookup_valid && dut.lookup_index == bin.context, "wrong context request");
                clock();
            }
            dut.lookup_ready = 1;
            clock();
            dut.lookup_ready = 0;
            check(dut.context_ready && !dut.lookup_valid && !dut.cmd_valid, "lookup did not retire once");
            clock();
            dut.context_valid = 1;
            dut.context_state = state;
            dut.context_mps = mps;
            clock();
            dut.context_valid = 0;
            dut.context_state ^= 63;
            dut.context_mps = !mps;
        }
        for (unsigned wait = 0; wait < 3; ++wait) {
            check(dut.cmd_valid && !dut.lookup_valid && dut.cmd_mode == (bin.terminate ? 2 : 0),
                  "wrong arithmetic command");
            if (!bin.terminate)
                check(dut.cmd_state == state && dut.cmd_mps == mps, "arithmetic parameters changed under stall");
            clock();
        }
        dut.cmd_ready = 1;
        clock();
        dut.cmd_ready = 0;
        check(dut.rsp_ready && !dut.cmd_valid, "command did not retire once");
        clock();
        dut.rsp_valid = 1;
        dut.rsp_bin = bin.value;
        dut.rsp_context_valid = !bin.terminate && !bad;
        dut.rsp_state = state ^ 63;
        dut.rsp_mps = !mps;
        clock();
        dut.rsp_valid = 0;
        dut.rsp_bin = !bin.value;
        dut.rsp_state ^= 63;
        dut.rsp_mps = mps;
        if (!bin.terminate && !bad) {
            for (unsigned wait = 0; wait < 4; ++wait) {
                check(dut.update_valid && !dut.cmd_valid && !dut.lookup_valid && !dut.result_valid &&
                      dut.update_index == bin.context && dut.update_state == (state ^ 63) &&
                      dut.update_mps == !mps, "context update changed under stall or advanced prematurely");
                clock();
            }
            dut.update_ready = 1;
            clock();
            dut.update_ready = 0;
        }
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

    void run(unsigned type, bool tx_allowed, bool tx, unsigned neighbors, bool bad = false) {
        check(dut.mb_ready, "macroblock controller busy at admission");
        const unsigned address = 12000 + neighbors;
        dut.mb_address = address;
        dut.mb_transform_8x8_allowed = tx_allowed;
        dut.left_available = neighbors & 1;
        dut.left_i16_or_pcm = (neighbors >> 1) & 1;
        dut.left_transform_8x8 = (neighbors >> 2) & 1;
        dut.top_available = (neighbors >> 3) & 1;
        dut.top_i16_or_pcm = (neighbors >> 4) & 1;
        dut.top_transform_8x8 = (neighbors >> 5) & 1;
        dut.mb_valid = 1;
        clock();
        dut.mb_valid = 0;
        dut.mb_address = 0;
        dut.left_available = !dut.left_available;
        dut.top_available = !dut.top_available;

        const auto term = [neighbors](unsigned mask) { return unsigned((neighbors & mask) == mask); };
        std::vector<Bin> bins{{3 + term(3) + term(24), type != 0}};
        const bool i16 = type > 0 && type < 25;
        const unsigned mode = i16 ? (type - 1) % 4 : 0;
        const unsigned chroma = i16 ? ((type - 1) / 4) % 3 : 0;
        const bool luma = i16 && type >= 13;
        if (i16) {
            bins.push_back({0, false, true});
            bins.push_back({6, luma});
            bins.push_back({7, chroma != 0});
            if (chroma != 0)
                bins.push_back({8, chroma == 2});
            bins.push_back({9, mode >= 2});
            bins.push_back({10, bool(mode & 1)});
        } else if (type == 25) {
            bins.push_back({0, true, true});
        } else if (tx_allowed) {
            bins.push_back({399 + term(5) + term(40), tx});
        }
        if (bad)
            feed_bin(bins.front(), true);
        else
            for (const auto &bin : bins)
                feed_bin(bin);
        for (unsigned wait = 0; wait < 4; ++wait) {
            check(dut.result_valid && !dut.mb_ready && !dut.update_valid && !dut.cmd_valid &&
                  dut.result_address == address && dut.result_error == bad, "wrong macroblock result handshake");
            if (!bad) {
                check(dut.result_mb_type == type && dut.result_transform_8x8 == tx &&
                      dut.result_cbp_valid == i16 && dut.result_intra16_mode == mode &&
                      dut.result_cbp_chroma == chroma && dut.result_cbp_luma == (luma ? 15 : 0),
                      "wrong normalized macroblock data");
            }
            clock();
        }
        dut.result_ready = 1;
        clock();
        dut.result_ready = 0;
        check(dut.mb_ready && !dut.result_valid, "result did not retire exactly once");
    }
};
}

int main() {
    try {
        Test test;
        for (unsigned neighbors = 0; neighbors < 64; ++neighbors) {
            for (unsigned type = 0; type < 26; ++type)
                test.run(type, false, false, neighbors);
            test.run(0, true, false, neighbors);
            test.run(0, true, true, neighbors);
        }
        test.run(0, false, false, 0, true);
        std::cout << "PASS 1792 I type/context cases and one rejected CABAC response\n";
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
