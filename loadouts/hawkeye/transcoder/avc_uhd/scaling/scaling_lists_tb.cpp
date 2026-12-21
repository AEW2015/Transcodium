#include "Vavc_pps_scaling_lists.h"
#include <array>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using Weight = std::array<unsigned, 4>;

void require(bool condition, const std::string &message) {
    if (!condition)
        throw std::runtime_error(message);
}

class Test {
    Vavc_pps_scaling_lists dut;

    void cycle() {
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
    }

public:
    Test() {
        dut.rst = 1;
        dut.start_valid = 0;
        dut.bit_valid = 0;
        dut.weight_ready = 0;
        dut.result_ready = 0;
        cycle();
        dut.rst = 0;
        dut.eval();
    }

    void run(const std::string &name, unsigned expected_error, unsigned expected_bits,
             const std::string &bits, const std::vector<Weight> &weights) {
        require(dut.start_ready, name + ": reader did not return to idle");
        dut.start_valid = 1;
        cycle();
        dut.start_valid = 0;
        size_t bit = 0, weight = 0;
        unsigned result_stalls = 0;
        bool offering_bit = false;
        for (unsigned elapsed = 0; elapsed < 20000; ++elapsed) {
            if (bit < bits.size() && elapsed % 11 >= 3)
                offering_bit = true;
            dut.bit_valid = offering_bit;
            dut.bit_data = bit < bits.size() && bits[bit] == '1';
            dut.bit_last = bit + 1 == bits.size();
            dut.weight_ready = (elapsed % 7 >= 3);
            dut.result_ready = result_stalls == 5;
            dut.eval();
            if (dut.bit_valid && dut.bit_ready) {
                ++bit;
                offering_bit = false;
            }
            if (dut.weight_valid) {
                require(weight < weights.size(), name + ": unexpected scaling weight");
                Weight got = {dut.weight_list, dut.weight_scan_index, dut.weight_raster_index, dut.weight_value};
                require(got == weights[weight], name + ": wrong scaling weight at row " + std::to_string(weight));
                if (dut.weight_ready)
                    ++weight;
            }
            if (dut.result_valid) {
                require(weight == weights.size(), name + ": scaling weights missing");
                require(dut.result_error == expected_error && dut.result_bits_read == expected_bits &&
                        bit == expected_bits, name + ": wrong terminal status or bits consumed");
                if (dut.result_ready) {
                    cycle();
                    dut.result_ready = 0;
                    dut.bit_valid = 0;
                    return;
                }
                ++result_stalls;
            }
            cycle();
        }
        throw std::runtime_error(name + ": scaling reader timed out");
    }
};
}

int main(int argc, char **argv) {
    if (argc != 2) {
        std::cerr << "usage: scaling_lists_tb vectors.txt\n";
        return 2;
    }
    try {
        std::ifstream vectors(argv[1]);
        require(bool(vectors), "cannot open vector file");
        Test test;
        std::string name, bits;
        unsigned expected_error, expected_bits, count;
        unsigned cases = 0;
        while (vectors >> name >> expected_error >> expected_bits >> count >> bits) {
            std::vector<Weight> expected(count);
            for (auto &weight : expected)
                require(bool(vectors >> weight[0] >> weight[1] >> weight[2] >> weight[3]), "short weight vector");
            test.run(name, expected_error, expected_bits, bits, expected);
            ++cases;
        }
        require(vectors.eof() && cases, "malformed or empty vector file");
        std::cout << "PASS " << cases << " PPS scaling-list vectors\n";
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
