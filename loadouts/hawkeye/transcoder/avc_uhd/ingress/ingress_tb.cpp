#include "Vingress_tb.h"
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>
#include <zlib.h>

namespace {
class Replay {
    Vingress_tb dut;
    std::vector<uint8_t> rbsp;
    std::vector<uint8_t> cabac;
    uint64_t cycles = 0;
    uint32_t au = 0;
    unsigned header = 0;
    bool within_nal = false;
    bool within_cabac = false;
    bool stalls;

    static int signed_bits(unsigned value, unsigned width) {
        const unsigned sign = 1U << (width - 1);
        return value >= sign ? int(value) - int(2 * sign) : int(value);
    }

    void finish_cabac() {
        if (!within_cabac || cabac.size() < 2)
            throw std::runtime_error("CABAC handoff ended before the first nine bits");
        const unsigned initial = (unsigned(cabac[0]) << 1) | (cabac[1] >> 7);
        std::cout << "D " << cabac.size() << ' ' << crc32(0, cabac.data(), cabac.size())
                  << ' ' << initial << '\n';
        cabac.clear();
        within_cabac = false;
    }

    void observe_cabac_payload() {
        if (!within_cabac)
            throw std::runtime_error("CABAC payload before its header event");
        if (dut.slice_data_error) {
            cabac.clear();
            within_cabac = false;
            return;
        }
        for (unsigned index = 0; index < unsigned(dut.slice_data_count); ++index)
            cabac.push_back(uint8_t(dut.slice_data >> (8 * index)));
        if (dut.slice_data_last)
            finish_cabac();
    }

    void observe_token() {
        if (dut.nal_start) {
            if (within_nal)
                throw std::runtime_error("NAL started before previous NAL ended");
            header = dut.nal_header;
            within_nal = true;
        }
        if (dut.rbsp_count && !within_nal)
            throw std::runtime_error("RBSP bytes without a NAL header");
        for (unsigned index = 0; index < unsigned(dut.rbsp_count); ++index)
            rbsp.push_back(uint8_t(dut.rbsp_data >> (8 * index)));
        if (dut.framing_error)
            std::cout << "F " << au << '\n';
        if (dut.nal_end && within_nal) {
            auto checksum = crc32(0, rbsp.data(), rbsp.size());
            std::cout << "N " << au << ' ' << header << ' ' << rbsp.size() << ' ' << checksum << '\n';
            rbsp.clear();
            within_nal = false;
        }
        if (dut.au_end) {
            if (within_nal)
                throw std::runtime_error("access unit ended inside a NAL");
            ++au;
        }
    }

    void observe_header() {
        unsigned kind = dut.event_nal_type;
        std::cout << "H " << unsigned(dut.event_error) << ' ' << kind << ' '
                  << unsigned(dut.event_nal_ref_idc);
        if (!dut.event_error) {
            if (kind == 7) {
                std::cout << ' ' << unsigned(dut.event_profile) << ' ' << unsigned(dut.event_level)
                          << ' ' << unsigned(dut.event_sps_id) << ' ' << unsigned(dut.event_width_mbs)
                          << ' ' << unsigned(dut.event_height_mbs) << ' ' << unsigned(dut.event_frame_num_bits)
                          << ' ' << unsigned(dut.event_poc_bits) << ' ' << unsigned(dut.event_max_refs);
            } else if (kind == 8) {
                std::cout << ' ' << unsigned(dut.event_pps_id) << ' ' << unsigned(dut.event_sps_id)
                          << ' ' << unsigned(dut.event_cabac) << ' ' << unsigned(dut.event_transform8x8)
                          << ' ' << unsigned(dut.event_scaling_matrix)
                          << ' ' << signed_bits(dut.event_init_qp_minus26, 7)
                          << ' ' << unsigned(dut.event_refs_l0_minus1) << ' ' << unsigned(dut.event_refs_l1_minus1);
            } else {
                std::cout << ' ' << unsigned(dut.event_first_mb) << ' ' << unsigned(dut.event_slice_type)
                          << ' ' << unsigned(dut.event_pps_id) << ' ' << unsigned(dut.event_frame_num)
                          << ' ' << unsigned(dut.event_idr_id) << ' ' << unsigned(dut.event_poc_lsb)
                          << ' ' << signed_bits(dut.event_slice_qp_delta, 7) << ' ' << unsigned(dut.event_slice_qp_y)
                          << ' ' << unsigned(dut.event_cabac_init_idc) << ' ' << unsigned(dut.event_deblock_idc)
                          << ' ' << unsigned(dut.event_direct_spatial_mv) << ' ' << unsigned(dut.event_refs_l0_minus1)
                          << ' ' << unsigned(dut.event_refs_l1_minus1) << ' ' << unsigned(dut.event_no_output_prior)
                          << ' ' << unsigned(dut.event_long_term_reference)
                          << ' ' << signed_bits(dut.event_alpha_offset_div2, 4)
                          << ' ' << signed_bits(dut.event_beta_offset_div2, 4)
                          << ' ' << unsigned(dut.event_cabac_start_byte);
            }
        }
        std::cout << '\n';
        if (!dut.event_error && (kind == 1 || kind == 5)) {
            if (within_cabac)
                throw std::runtime_error("CABAC header before the previous CABAC payload ended");
            within_cabac = true;
            for (unsigned byte = dut.event_cabac_start_byte; byte < unsigned(dut.event_prefix_bytes); ++byte) {
                const unsigned position = unsigned(dut.event_prefix_bytes) - 1 - byte;
                cabac.push_back(uint8_t(dut.event_prefix[position / 4] >> (8 * (position % 4))));
            }
            if (dut.event_prefix_last)
                finish_cabac();
        }
    }

    bool cycle() {
        dut.event_ready = !stalls || (cycles % 23 >= 7);
        dut.slice_data_ready = !stalls || (cycles % 313 >= 11);
        dut.clk = 0;
        dut.eval();
        const bool accepted = dut.byte_valid && dut.byte_ready;
        if (dut.event_valid && dut.event_ready)
            observe_header();
        if (dut.slice_data_valid && dut.slice_data_ready)
            observe_cabac_payload();
        if (dut.take_token)
            observe_token();
        dut.clk = 1;
        dut.eval();
        ++cycles;
        return accepted;
    }

public:
    explicit Replay(bool backpressure) : stalls(backpressure) {
        dut.byte_valid = 0;
        dut.reset = 1;
        cycle();
        dut.reset = 0;
    }

    void packet(const std::vector<char> &bytes) {
        for (size_t index = 0; index < bytes.size(); ++index) {
            if (stalls && cycles % 997 == 0) {
                dut.byte_valid = 0;
                cycle();
            }
            dut.byte_data = uint8_t(bytes[index]);
            dut.byte_last = index + 1 == bytes.size();
            dut.byte_valid = 1;
            unsigned wait = 0;
            while (!cycle()) {
                if (++wait == 4096)
                    throw std::runtime_error("input stalled for 4096 cycles");
            }
        }
    }

    void finish() {
        dut.byte_valid = 0;
        const uint64_t input_cycles = cycles - 1;
        for (unsigned wait = 0; wait < 512; ++wait)
            cycle();
        if (within_nal || within_cabac)
            throw std::runtime_error("last NAL or CABAC handoff did not end");
        std::cout << "C " << au << ' ' << input_cycles << '\n';
        dut.final();
    }
};
}

int main(int argc, char **argv) {
    if (argc != 4) {
        std::cerr << "usage: ingress_tb access_units.h264 packet_lengths.txt stalls\n";
        return 2;
    }
    try {
        std::ifstream media(argv[1], std::ios::binary);
        std::ifstream lengths(argv[2]);
        if (!media || !lengths)
            throw std::runtime_error("cannot open replay input");
        Replay replay(std::string(argv[3]) == "1");
        size_t size;
        while (lengths >> size) {
            if (!size)
                throw std::runtime_error("empty access unit");
            std::vector<char> bytes(size);
            if (!media.read(bytes.data(), bytes.size()))
                throw std::runtime_error("access unit ended early");
            replay.packet(bytes);
        }
        if (!lengths.eof() || media.peek() != std::char_traits<char>::eof())
            throw std::runtime_error("invalid replay length manifest");
        replay.finish();
        return 0;
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
