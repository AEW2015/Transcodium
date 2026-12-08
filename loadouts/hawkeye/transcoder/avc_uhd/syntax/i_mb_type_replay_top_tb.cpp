#include "Vi_mb_type_replay_top.h"
#include <algorithm>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
struct Vector {
    unsigned au, address, qp, init_offset, type, tx, bits, updates, range, offset, start_byte;
    std::string prefix, continuation;
    unsigned chroma, pred_bits, pred_updates, pred_range, pred_offset;
    uint64_t luma_modes;
    int delta;
    unsigned qp_present, cbp_luma, cbp_chroma, qp_y, qp_bits, qp_updates, qp_range, qp_offset;
};

std::vector<uint8_t> bytes(const std::string &hex) {
    if (hex == "-")
        return {};
    if (hex.size() % 2)
        throw std::runtime_error("partial hexadecimal byte");
    std::vector<uint8_t> result;
    for (size_t index = 0; index < hex.size(); index += 2)
        result.push_back(uint8_t(std::stoul(hex.substr(index, 2), nullptr, 16)));
    return result;
}

class Replay {
    Vi_mb_type_replay_top dut;
    bool data_accepted = false;
    unsigned cycles = 0;

    void cycle() {
        dut.update_ready = cycles % 7 >= 3;
        dut.clk = 0;
        dut.eval();
        data_accepted = dut.slice_data_valid && dut.slice_data_ready;
        dut.clk = 1;
        dut.eval();
        ++cycles;
    }

public:
    void run(const Vector &vector, bool prediction, bool qp) {
        const auto require = [&vector](bool condition, const char *message) {
            if (!condition)
                throw std::runtime_error("AU " + std::to_string(vector.au) + " macroblock " +
                                         std::to_string(vector.address) + ": " + message);
        };
        const auto prefix = bytes(vector.prefix);
        const auto tail = bytes(vector.continuation);
        require(prefix.size() <= 18 && vector.start_byte <= prefix.size(), "bad prefix vector length");
        dut.rst = 1;
        dut.event_valid = 0;
        dut.slice_data_valid = 0;
        dut.slice_finish = 0;
        dut.mb_valid = 0;
        dut.result_ready = 0;
        dut.prediction_enable = prediction;
        dut.prediction_ready = 0;
        dut.qp_enable = qp;
        dut.qp_ready = 0;
        cycle();
        dut.rst = 0;
        dut.eval();
        require(dut.event_ready, "feeder did not return to idle");
        dut.slice_qpy = vector.qp;
        dut.event_prefix_bytes = prefix.size();
        dut.event_cabac_start_byte = vector.start_byte;
        dut.event_prefix_last = tail.empty();
        for (unsigned index = 0; index < 5; ++index)
            dut.event_prefix[index] = 0;
        for (unsigned index = 0; index < prefix.size(); ++index) {
            const unsigned position = prefix.size() - 1 - index;
            dut.event_prefix[position / 4] |= uint32_t(prefix[index]) << (8 * (position % 4));
        }
        dut.event_valid = 1;
        cycle();
        dut.event_valid = 0;

        size_t sent = 0, pending = 0;
        const auto transfer = [&]() {
            if (!pending && sent < tail.size() && cycles % 11 >= 3) {
                pending = std::min<size_t>(tail.size() - sent, 3);
                dut.slice_data = 0;
                for (unsigned index = 0; index < pending; ++index)
                    dut.slice_data |= uint32_t(tail[sent + index]) << (8 * index);
                dut.slice_data_count = pending;
                dut.slice_data_last = sent + pending == tail.size();
            }
            dut.slice_data_valid = pending != 0;
            cycle();
            if (data_accepted) {
                sent += pending;
                pending = 0;
            }
            require(!dut.slice_error, "feeder reported a slice error");
        };
        for (unsigned wait = 0; !dut.start_done && wait < 128; ++wait)
            transfer();
        require(dut.start_done && !dut.start_error && dut.cod_offset == vector.init_offset &&
                dut.cod_range == 510 && dut.bits_read == 9, "wrong CABAC initialization");
        require(dut.mb_ready, "I macroblock controller is busy");
        dut.mb_address = vector.address;
        dut.mb_transform_8x8_allowed = 1;
        dut.mb_valid = 1;
        transfer();
        dut.mb_valid = 0;
        for (unsigned wait = 0; !dut.result_valid && wait < 384; ++wait)
            transfer();
        const bool i16 = vector.type > 0 && vector.type < 25;
        for (unsigned stall = 0; stall < 5; ++stall) {
            require(dut.result_valid && !dut.result_error && dut.result_address == vector.address &&
                    dut.result_mb_type == vector.type && dut.result_transform_8x8 == vector.tx &&
                    dut.result_cbp_valid == i16, "wrong I macroblock type or transform flag");
            if (i16) {
                require(dut.result_intra16_mode == (vector.type - 1) % 4 &&
                        dut.result_cbp_chroma == ((vector.type - 1) / 4) % 3 &&
                        dut.result_cbp_luma == (vector.type >= 13 ? 15 : 0), "wrong I16x16 mode or CBP");
            }
            require(dut.bits_read == vector.bits && dut.context_updates == vector.updates &&
                    dut.cod_range == vector.range && dut.cod_offset == vector.offset,
                    "wrong CABAC state or consumed bits at syntax boundary");
            transfer();
        }
        dut.result_ready = 1;
        if (prediction) {
            transfer();
            dut.result_ready = 0;
            for (unsigned wait = 0; !dut.prediction_valid && wait < 2048; ++wait)
                transfer();
            for (unsigned stall = 0; stall < 5; ++stall) {
                require(dut.prediction_valid && !dut.prediction_error && dut.prediction_address == vector.address &&
                        dut.prediction_luma_valid == (vector.type == 0) &&
                        dut.prediction_luma_modes == vector.luma_modes && dut.prediction_chroma_mode == vector.chroma,
                        "wrong I macroblock prediction modes");
                require(dut.bits_read == vector.pred_bits && dut.context_updates == vector.pred_updates &&
                        dut.cod_range == vector.pred_range && dut.cod_offset == vector.pred_offset,
                        "wrong CABAC state at end of prediction modes");
                transfer();
            }
            dut.prediction_ready = 1;
        }
        if (qp) {
            transfer();
            dut.prediction_ready = 0;
            for (unsigned wait = 0; !dut.qp_valid && wait < 2048; ++wait)
                transfer();
            for (unsigned stall = 0; stall < 5; ++stall) {
                const int delta = dut.qp_delta & 64 ? int(dut.qp_delta) - 128 : int(dut.qp_delta);
                require(dut.qp_valid && !dut.qp_error && dut.qp_address == vector.address &&
                        dut.qp_delta_present == vector.qp_present && dut.qp_cbp_luma == vector.cbp_luma &&
                        dut.qp_cbp_chroma == vector.cbp_chroma && dut.qp_y == vector.qp_y && delta == vector.delta,
                        "wrong coded block pattern or QP");
                require(dut.bits_read == vector.qp_bits && dut.context_updates == vector.qp_updates &&
                        dut.cod_range == vector.qp_range && dut.cod_offset == vector.qp_offset,
                        "wrong CABAC state at end of CBP/QP");
                transfer();
            }
            dut.qp_ready = 1;
        }
        dut.slice_finish = 1;
        transfer();
        dut.result_ready = 0;
        dut.prediction_ready = 0;
        dut.qp_ready = 0;
        dut.slice_finish = 0;
        for (unsigned wait = 0; !dut.slice_complete && wait < 128; ++wait)
            transfer();
        require(dut.slice_complete && sent == tail.size() && !dut.result_valid && !dut.prediction_valid && !dut.qp_valid,
                "test slice did not drain and retire once");
    }
};
}

int main(int argc, char **argv) {
    if (argc != 2 && (argc != 3 || (std::string(argv[2]) != "--prediction" && std::string(argv[2]) != "--qp"))) {
        std::cerr << "usage: i_mb_type_replay vectors.txt [--prediction|--qp]\n";
        return 2;
    }
    try {
        std::ifstream vectors(argv[1]);
        if (!vectors)
            throw std::runtime_error("cannot read original slice replay vectors");
        Replay replay;
        Vector v;
        const bool prediction = argc == 3;
        const bool qp = argc == 3 && std::string(argv[2]) == "--qp";
        unsigned count = 0;
        while (vectors >> v.au >> v.address >> v.qp >> v.init_offset >> v.type >> v.tx >> v.bits >>
               v.updates >> v.range >> v.offset >> v.start_byte >> v.prefix >> v.continuation) {
            if (prediction) {
                vectors >> v.chroma >> std::hex >> v.luma_modes >> std::dec >> v.pred_bits >>
                           v.pred_updates >> v.pred_range >> v.pred_offset;
                if (!vectors)
                    throw std::runtime_error("missing prediction mode vector fields");
            }
            if (qp) {
                vectors >> v.qp_present >> v.cbp_luma >> v.cbp_chroma >> v.delta >> v.qp_y >> v.qp_bits >>
                           v.qp_updates >> v.qp_range >> v.qp_offset;
                if (!vectors)
                    throw std::runtime_error("missing CBP/QP vector fields");
            }
            replay.run(v, prediction, qp);
            ++count;
        }
        if (!vectors.eof() || !count)
            throw std::runtime_error("malformed or empty vector input");
        std::cout << "PASS " << count << " original I slice first-macroblock "
                  << (qp ? "CBP/QP" : prediction ? "prediction" : "type") << " cases\n";
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
