#include "Vpb_mb_type_replay_top.h"
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
struct Vector {
    unsigned au, address, slice_type, qp, model, initial, mb_type, parts, width, height, mode0, mode1;
    unsigned bits, context_updates, range, offset;
    std::string payload;
    unsigned sub_types, sub_counts, sub_widths, sub_heights, sub_modes, sub_bits, sub_updates, sub_range, sub_offset;
};

class Replay {
    Vpb_mb_type_replay_top dut;
    unsigned cycles = 0;

    void clock() {
        dut.update_ready = cycles % 11 >= 5;
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
        ++cycles;
    }

public:
    void run(const Vector &v, bool subtypes) {
        const auto require = [&v](bool result, const char *message) {
            if (!result)
                throw std::runtime_error("AU " + std::to_string(v.au) + " MB " +
                                         std::to_string(v.address) + ": " + message);
        };
        require(v.payload.size() == 16, "CABAC excerpt has the wrong size");
        dut.rst = 1;
        dut.event_valid = 0;
        dut.slice_finish = 0;
        dut.mb_valid = 0;
        dut.result_ready = 0;
        dut.sub_enable = subtypes;
        dut.sub_ready = 0;
        clock();
        dut.rst = 0;
        dut.eval();
        require(dut.event_ready, "feeder was not ready after reset");
        dut.slice_model = v.model + 1;
        dut.slice_qpy = v.qp;
        dut.payload = std::stoull(v.payload, nullptr, 16);
        dut.event_valid = 1;
        clock();
        dut.event_valid = 0;
        for (unsigned wait = 0; !dut.start_done && wait < 128; ++wait)
            clock();
        require(dut.start_done && !dut.start_error && !dut.slice_error && dut.cod_offset == v.initial &&
                dut.cod_range == 510 && dut.bits_read == 9, "wrong CABAC initialization");
        require(dut.mb_ready, "macroblock admission was not ready");
        dut.mb_address = v.address;
        dut.mb_slice_type = v.slice_type;
        dut.mb_valid = 1;
        clock();
        dut.mb_valid = 0;
        for (unsigned wait = 0; !dut.result_valid && wait < 384; ++wait)
            clock();
        require(dut.skip_done && !dut.skip_error, "wrong first macroblock skip decision");
        for (unsigned stall = 0; stall < 6; ++stall) {
            require(dut.result_valid && !dut.result_error && !dut.result_intra && !dut.slice_error &&
                    dut.result_address == v.address && dut.result_mb_type == v.mb_type,
                    "wrong normalized macroblock type or terminal status");
            require(dut.result_parts == v.parts && dut.result_part_width == v.width &&
                    dut.result_part_height == v.height && dut.result_part_mode0 == v.mode0 &&
                    dut.result_part_mode1 == v.mode1 && dut.result_subtypes == (v.mode0 == 5),
                    "wrong macroblock partition metadata");
            require(dut.bits_read == v.bits && dut.context_updates == v.context_updates &&
                    dut.cod_range == v.range && dut.cod_offset == v.offset,
                    "wrong CABAC state or consumed bits at subtype/prediction boundary");
            clock();
        }
        dut.result_ready = 1;
        if (subtypes) {
            require(dut.result_subtypes, "submacroblock replay did not reach a subtype handoff");
            clock();
            dut.result_ready = 0;
            for (unsigned wait = 0; !dut.sub_valid && wait < 1024; ++wait)
                clock();
            for (unsigned stall = 0; stall < 5; ++stall) {
                require(dut.sub_valid && !dut.sub_error && !dut.slice_error && dut.sub_address == v.address &&
                        dut.sub_types == v.sub_types && dut.sub_counts == v.sub_counts &&
                        dut.sub_widths == v.sub_widths && dut.sub_heights == v.sub_heights && dut.sub_modes == v.sub_modes,
                        "wrong four submacroblock descriptors");
                require(dut.bits_read == v.sub_bits && dut.context_updates == v.sub_updates &&
                        dut.cod_range == v.sub_range && dut.cod_offset == v.sub_offset,
                        "wrong CABAC state or consumed bits at end of subtypes");
                clock();
            }
            dut.sub_ready = 1;
        }
        dut.slice_finish = 1;
        clock();
        dut.result_ready = 0;
        dut.sub_ready = 0;
        dut.slice_finish = 0;
        require(dut.slice_complete && !dut.result_valid && !dut.sub_valid,
                "macroblock did not retire and drain the bounded test excerpt");
    }
};
}

int main(int argc, char **argv) {
    if (argc != 2 && (argc != 3 || std::string(argv[2]) != "--subtypes")) {
        std::cerr << "usage: pb_mb_type_replay vectors.txt [--subtypes]\n";
        return 2;
    }
    try {
        std::ifstream vectors(argv[1]);
        if (!vectors)
            throw std::runtime_error("cannot open replay vector file");
        Replay replay;
        Vector v;
        const bool subtypes = argc == 3;
        unsigned count = 0;
        while (vectors >> v.au >> v.address >> v.slice_type >> v.qp >> v.model >> v.initial >> v.mb_type >>
               v.parts >> v.width >> v.height >> v.mode0 >> v.mode1 >> v.bits >> v.context_updates >>
               v.range >> v.offset >> v.payload) {
            if (subtypes) {
                vectors >> v.sub_types >> v.sub_counts >> v.sub_widths >> v.sub_heights >> v.sub_modes >>
                           v.sub_bits >> v.sub_updates >> v.sub_range >> v.sub_offset;
                if (!vectors)
                    throw std::runtime_error("missing submacroblock vector fields");
            }
            replay.run(v, subtypes);
            ++count;
        }
        if (!vectors.eof() || !count)
            throw std::runtime_error("malformed or empty P/B vector input");
        std::cout << "PASS " << count << " original P/B first coded macroblock "
                  << (subtypes ? "subtype" : "type") << " cases\n";
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
