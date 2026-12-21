#include "Vavc_cabac_mps_pair.h"

#include <array>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

static void replay(Vavc_cabac_mps_pair& dut, const char* path, const char* label) {
    std::ifstream stream(path);
    if (!stream) throw std::runtime_error("cannot open stimulus file");

    unsigned request, range, offset, first_state, first_mps, second_state, second_mps, same_context;
    unsigned cases = 0, accepted = 0, forwarded = 0, needs_renorm = 0;
    while (stream >> request) {
        if (!(stream >> range >> offset >> first_state >> first_mps >> second_state >> second_mps >> same_context)) {
            throw std::runtime_error("incomplete input vector");
        }
        std::array<unsigned, 10> expected{};
        for (auto& value : expected) {
            if (!(stream >> value)) throw std::runtime_error("incomplete expected result");
        }

        dut.pair_request = request;
        dut.cod_range = range;
        dut.cod_offset = offset;
        dut.first_state = first_state;
        dut.first_mps = first_mps;
        dut.second_state = second_state;
        dut.second_mps = second_mps;
        dut.same_context = same_context;
        dut.eval();

        const std::array<unsigned, 10> actual{
            dut.pair_valid, dut.first_bin, dut.first_next_state, dut.first_next_mps,
            dut.second_bin, dut.second_next_state, dut.second_next_mps, dut.next_range,
            dut.next_offset, dut.second_needs_renorm
        };
        if (actual[0] != expected[0] || (actual[0] && actual != expected)) {
            std::cerr << label << " case " << cases << " expected ";
            for (auto value : expected) std::cerr << value << ' ';
            std::cerr << " actual ";
            for (auto value : actual) std::cerr << value << ' ';
            std::cerr << '\n';
            throw std::runtime_error("pair validity, context update or arithmetic result differs");
        }
        ++cases;
        if (actual[0]) {
            ++accepted;
            forwarded += same_context;
            needs_renorm += actual.back();
        }
    }
    if (!stream.eof() || !cases) throw std::runtime_error("vector file ended outside a complete replay");
    std::cout << label << ' ' << cases << ' ' << accepted << ' ' << forwarded << ' ' << needs_renorm << '\n';
}

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    try {
        Vavc_cabac_mps_pair dut;
        replay(dut, argv[1], "directed");
        replay(dut, argv[2], "sony_au0_vcl4");
        dut.final();
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
    return 0;
}
