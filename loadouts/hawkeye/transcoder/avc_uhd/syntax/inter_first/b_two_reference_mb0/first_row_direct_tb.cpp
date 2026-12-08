#include "Vavc_uhd_b_first_row_direct.h"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>

static void check(bool valid, const char* message) {
    if (!valid) throw std::runtime_error(message);
}

int main(int argc, char** argv) try {
    check(argc == 2, "expected the native AU4/AU5 Direct vectors");
    std::ifstream input(argv[1]);
    check(bool(input), "could not open native Direct vectors");
    Vavc_uhd_b_first_row_direct rtl;
    unsigned au, mb, list, intra, long_term, whole, ref0;
    int west_x, west_y, expected_x, expected_y;
    uint64_t colocated_x, colocated_y;
    unsigned count = 0;
    while (input >> au >> mb >> list >> west_x >> west_y >> intra >> long_term >> whole >> ref0
                 >> colocated_x >> colocated_y >> expected_x >> expected_y) {
        rtl.left_list_valid = 1u << list;
        rtl.left_mv_x = west_x;
        rtl.left_mv_y = west_y;
        rtl.colocated_intra = intra;
        rtl.colocated_long_term = long_term;
        rtl.colocated_partition_16x16 = whole;
        rtl.colocated_l0_is_ref0 = ref0;
        rtl.colocated_mv_x = colocated_x;
        rtl.colocated_mv_y = colocated_y;
        rtl.eval();
        check(rtl.supported && rtl.result_list == list && static_cast<int16_t>(rtl.result_mv_x) == expected_x &&
              static_cast<int16_t>(rtl.result_mv_y) == expected_y, "native co-located Direct vector differs");

        // Retain the actual left predictor and change only the P reference motion.
        rtl.colocated_l0_is_ref0 = 15;
        rtl.colocated_mv_x = UINT64_C(0x0001ffff00010000);
        rtl.colocated_mv_y = UINT64_C(0x0000ffff00000001);
        rtl.eval();
        check(rtl.supported && rtl.result_list == list && rtl.result_mv_x == 0 && rtl.result_mv_y == 0,
              "near-zero co-located motion did not zero the current predictor");
        rtl.colocated_intra = 1;
        rtl.eval();
        check(rtl.supported && rtl.result_list == list && static_cast<int16_t>(rtl.result_mv_x) == west_x &&
              static_cast<int16_t>(rtl.result_mv_y) == west_y, "co-located intra did not restore the left predictor");
        std::cout << "DIRECT " << au << ' ' << mb << ' ' << list << ' ' << expected_x << ' ' << expected_y << " 2\n";
        ++count;
    }
    check(input.eof() && count == 2, "native Direct vectors did not contain both original cases");
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
