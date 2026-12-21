#include "Vavc_cabac_pb_mb_type.h"
#include <array>
#include <iostream>
#include <stdexcept>
#include <string>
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

constexpr std::array<std::array<unsigned, 2>, 9> b_pairs{{
    {1, 1}, {2, 2}, {1, 2}, {2, 1}, {1, 3}, {2, 3}, {3, 1}, {3, 2}, {3, 3}
}};
constexpr std::array<const char *, 23> b_paths{{
    "0", "100", "101", "110000", "110001", "110010", "110011", "110100",
    "110101", "110110", "110111", "111110", "1110000", "1110001", "1110010",
    "1110011", "1110100", "1110101", "1110110", "1110111", "1111000", "1111001", "111111"
}};
constexpr std::array<const char *, 4> p_paths{{"000", "011", "010", "001"}};

class Test {
    Vavc_cabac_pb_mb_type dut;

    void clock() {
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
    }

    void feed(Bin bin) {
        if (!bin.terminate) {
            check(dut.lookup_valid && dut.lookup_index == bin.context, "incorrect P/B context index");
            clock();
            check(dut.lookup_valid && dut.lookup_index == bin.context, "lookup changed under stall");
            dut.lookup_ready = 1;
            clock();
            dut.lookup_ready = 0;
            check(dut.context_ready && !dut.lookup_valid, "lookup was not retired exactly once");
            dut.context_valid = 1;
            dut.context_state = 42;
            dut.context_mps = 1;
            clock();
            dut.context_valid = 0;
        }
        check(dut.cmd_valid && dut.cmd_mode == (bin.terminate ? 2 : 0), "incorrect P/B CABAC command");
        if (!bin.terminate)
            check(dut.cmd_state == 42 && dut.cmd_mps, "incorrect P/B decision context state");
        dut.cmd_ready = 1;
        clock();
        dut.cmd_ready = 0;
        check(dut.rsp_ready && !dut.cmd_valid, "arithmetic command was not retired exactly once");
        dut.rsp_valid = 1;
        dut.rsp_bin = bin.value;
        dut.rsp_context_valid = !bin.terminate;
        dut.rsp_state = 17;
        dut.rsp_mps = 0;
        clock();
        dut.rsp_valid = 0;
        if (!bin.terminate) {
            for (unsigned stall = 0; stall < 3; ++stall) {
                check(dut.update_valid && !dut.lookup_valid && !dut.cmd_valid && dut.update_index == bin.context &&
                      dut.update_state == 17 && !dut.update_mps, "wrong P/B context update under stall");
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

    void run(unsigned slice, unsigned type, unsigned neighbor) {
        check(dut.mb_ready, "P/B macroblock type controller busy at admission");
        const bool b = slice == 1 || slice == 6;
        const unsigned intra_offset = b ? 23 : 5;
        const bool intra = type >= intra_offset;
        const unsigned intra_type = intra ? type - intra_offset : 0;
        const bool i16 = intra_type > 0 && intra_type < 25;
        const unsigned intra_mode = i16 ? (intra_type - 1) % 4 : 0;
        const unsigned chroma = i16 ? ((intra_type - 1) / 4) % 3 : 0;
        const bool luma = i16 && intra_type >= 13;
        dut.mb_slice_type = slice;
        dut.mb_address = 7920 + neighbor;
        dut.left_available = neighbor & 1;
        dut.left_direct = (neighbor >> 1) & 1;
        dut.top_available = (neighbor >> 2) & 1;
        dut.top_direct = (neighbor >> 3) & 1;
        dut.mb_valid = 1;
        clock();
        dut.mb_valid = 0;

        if (b) {
            const std::string code = intra ? "111101" : b_paths[type];
            const unsigned first = 27 + ((neighbor & 3) == 1) + ((neighbor >> 2) == 1);
            for (size_t index = 0; index < code.size(); ++index) {
                const unsigned context = index == 0 ? first : index == 1 ? 30 :
                                         index == 2 && code[1] == '1' ? 31 : 32;
                feed({context, code[index] == '1'});
            }
        } else {
            const std::string code = intra ? "1" : p_paths[type];
            feed({14, code[0] == '1'});
            if (!intra) {
                feed({15, code[1] == '1'});
                feed({code[1] == '1' ? 17U : 16U, code[2] == '1'});
            }
        }
        if (intra) {
            const unsigned base = b ? 32 : 17;
            feed({base, intra_type != 0});
            if (intra_type != 0)
                feed({0, intra_type == 25, true});
            if (i16) {
                feed({base + 1, luma});
                feed({base + 2, chroma != 0});
                if (chroma)
                    feed({base + 2, chroma == 2});
                feed({base + 3, intra_mode > 1});
                feed({base + 3, bool(intra_mode & 1)});
            }
        }
        unsigned count = 0, width = 0, height = 0, mode0 = 0, mode1 = 0;
        const bool sub = !intra && type == (b ? 22U : 3U);
        if (sub) {
            count = 4;
            width = height = 8;
            mode0 = 5;
        } else if (!intra && b && type == 0) {
            width = height = 8;
            mode0 = 4;
        } else if (!intra && (b ? type <= 3 : type == 0)) {
            count = 1;
            width = height = 16;
            mode0 = b ? type : 1;
        } else if (!intra) {
            count = 2;
            const bool tall = b ? type % 2 : type == 2;
            width = tall ? 8 : 16;
            height = tall ? 16 : 8;
            mode0 = b ? b_pairs[(type - 4) / 2][0] : 1;
            mode1 = b ? b_pairs[(type - 4) / 2][1] : 1;
        }
        for (unsigned stall = 0; stall < 3; ++stall) {
            check(dut.result_valid && !dut.result_error && dut.result_address == 7920 + neighbor &&
                  dut.result_mb_type == type && dut.result_intra == intra && dut.result_intra_type == intra_type,
                  "wrong normalized P/B macroblock type");
            check(dut.result_intra16_mode == intra_mode && dut.result_i16_cbp_chroma == chroma &&
                  dut.result_i16_cbp_luma == (luma ? 15 : 0), "wrong embedded I16x16 fields");
            check(dut.result_parts == count && dut.result_part_width == width && dut.result_part_height == height &&
                  dut.result_part_mode0 == mode0 && dut.result_part_mode1 == mode1 && dut.result_subtypes == sub,
                  "incorrect P/B partition metadata");
            clock();
        }
        dut.result_ready = 1;
        clock();
        dut.result_ready = 0;
        check(dut.mb_ready && !dut.result_valid, "P/B macroblock type result did not retire once");
    }
};
}

int main() {
    try {
        Test test;
        for (unsigned neighbor = 0; neighbor < 16; ++neighbor) {
            for (unsigned slice : {0, 5})
                for (unsigned type = 0; type <= 30; ++type)
                    if (type != 4)
                        test.run(slice, type, neighbor);
            for (unsigned slice : {1, 6})
                for (unsigned type = 0; type <= 48; ++type)
                    test.run(slice, type, neighbor);
        }
        std::cout << "PASS 2528 P/B normalized macroblock type cases\n";
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
