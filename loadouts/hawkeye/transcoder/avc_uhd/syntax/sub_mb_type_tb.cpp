#include "Vavc_cabac_sub_mb_type.h"
#include <array>
#include <iostream>
#include <stdexcept>
#include <string_view>

namespace {
void check(bool result, const char *message) {
    if (!result)
        throw std::runtime_error(message);
}

struct Part {
    unsigned count, width, height, mode;
    std::string_view bins;
};

constexpr std::array<Part, 4> p_parts{{
    {1, 8, 8, 1, "1"}, {2, 8, 4, 1, "00"}, {2, 4, 8, 1, "011"}, {4, 4, 4, 1, "010"}
}};
constexpr std::array<Part, 13> b_parts{{
    {4, 4, 4, 4, "0"}, {1, 8, 8, 1, "100"}, {1, 8, 8, 2, "101"}, {1, 8, 8, 3, "11000"},
    {2, 8, 4, 1, "11001"}, {2, 4, 8, 1, "11010"}, {2, 8, 4, 2, "11011"}, {2, 4, 8, 2, "111000"},
    {2, 8, 4, 3, "111001"}, {2, 4, 8, 3, "111010"}, {4, 4, 4, 1, "111011"},
    {4, 4, 4, 2, "11110"}, {4, 4, 4, 3, "11111"}
}};

class Test {
    Vavc_cabac_sub_mb_type dut;

    void clock() {
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
    }

    void bin(unsigned index, bool value) {
        check(dut.lookup_valid && dut.lookup_index == index, "incorrect submacroblock context index");
        dut.lookup_ready = 1;
        clock();
        dut.lookup_ready = 0;
        check(dut.context_ready && !dut.lookup_valid, "submacroblock lookup did not retire once");
        dut.context_valid = 1;
        dut.context_state = 23;
        dut.context_mps = 1;
        clock();
        dut.context_valid = 0;
        check(dut.cmd_valid && dut.cmd_mode == 0 && dut.cmd_state == 23 && dut.cmd_mps,
              "wrong submacroblock arithmetic decision");
        dut.cmd_ready = 1;
        clock();
        dut.cmd_ready = 0;
        check(dut.rsp_ready && !dut.cmd_valid, "submacroblock command did not retire once");
        dut.rsp_valid = 1;
        dut.rsp_context_valid = 1;
        dut.rsp_bin = value;
        dut.rsp_state = 43;
        dut.rsp_mps = 0;
        clock();
        dut.rsp_valid = 0;
        clock();
        check(dut.update_valid && !dut.lookup_valid && !dut.cmd_valid && dut.update_index == index &&
              dut.update_state == 43 && !dut.update_mps, "submacroblock context update changed under stall");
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

    void run(unsigned slice, unsigned sequence) {
        const bool b = slice == 1 || slice == 6;
        const unsigned radix = b ? b_parts.size() : p_parts.size();
        check(dut.mb_ready, "submacroblock controller busy at admission");
        dut.mb_address = 16080;
        dut.mb_slice_type = slice;
        dut.mb_type = b ? 22 : 3;
        dut.mb_valid = 1;
        clock();
        dut.mb_valid = 0;
        unsigned types = 0, counts = 0, widths = 0, heights = 0, modes = 0;
        for (unsigned slot = 0; slot < 4; ++slot) {
            const unsigned type = sequence % radix;
            sequence /= radix;
            const auto &part = b ? b_parts[type] : p_parts[type];
            for (unsigned index = 0; index < part.bins.size(); ++index) {
                const unsigned context = b ? (index < 2 ? 36 + index : index == 2 && part.bins[1] == '1' ? 38 : 39)
                                           : 21 + index;
                bin(context, part.bins[index] == '1');
            }
            types |= type << (4 * slot);
            counts |= part.count << (3 * slot);
            widths |= part.width << (4 * slot);
            heights |= part.height << (4 * slot);
            modes |= part.mode << (3 * slot);
        }
        for (unsigned stall = 0; stall < 3; ++stall) {
            check(dut.result_valid && !dut.result_error && dut.result_address == 16080 &&
                  dut.result_types == types && dut.result_counts == counts && dut.result_widths == widths &&
                  dut.result_heights == heights && dut.result_modes == modes, "wrong packed submacroblock result");
            clock();
        }
        dut.result_ready = 1;
        clock();
        dut.result_ready = 0;
        check(dut.mb_ready && !dut.result_valid, "submacroblock result did not retire once");
    }
};
}

int main() {
    try {
        Test test;
        for (unsigned slice : {0, 5})
            for (unsigned sequence = 0; sequence < 256; ++sequence)
                test.run(slice, sequence);
        for (unsigned slice : {1, 6})
            for (unsigned sequence = 0; sequence < 28561; ++sequence)
                test.run(slice, sequence);
        std::cout << "PASS 57634 P/B submacroblock type combinations\n";
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
