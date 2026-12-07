// SPDX-License-Identifier: 0BSD
#include "Vprores_transcode_axi.h"
#include "axi256_memory.hpp"

#include <array>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
#ifdef STRIP_TEST
constexpr bool strip_test = true;
#else
constexpr bool strip_test = false;
#endif
#ifdef PACKED_TEST
constexpr bool packed_test = true;
#else
constexpr bool packed_test = false;
#endif
constexpr uint64_t frame_base = 0x84000000;
constexpr size_t pcm_frame_bytes = 120 * 68 * 384;
constexpr size_t hd_frame_bytes = 1920 * 1080 * 3 / 2;
constexpr std::array<const char*, 8> activity_names = {
    "entropy_lane_0", "entropy_lane_1", "entropy_lane_2", "input_starved",
    "reconstruct_active", "reconstruct_waiting", "sample_stalled", "output_stalled"
};

std::vector<uint8_t> read_file(const char* path) {
    std::ifstream file(path, std::ios::binary);
    if (!file) throw std::runtime_error(std::string("cannot open ") + path);
    return {std::istreambuf_iterator<char>(file), {}};
}

void verify_byte(const std::vector<uint8_t>& expected, size_t offset, uint8_t value, const char* stage) {
    if (offset >= expected.size() || value != expected[offset])
        throw std::runtime_error(std::string(stage) + " mismatch at byte " + std::to_string(offset));
}
}

int main(int argc, char** argv) try {
    if (argc < 5 || (argc - 3) % 2 != 0)
        throw std::runtime_error("usage: prores_avc_tb reference.pcm capture.h264 input.prores expected.h264 [...]");
    const auto pcm = read_file(argv[1]);
    std::ofstream capture(argv[2], std::ios::binary);
    std::vector<std::vector<uint8_t>> inputs, expected;
    for (int arg = 3; arg < argc; arg += 2) {
        inputs.push_back(read_file(argv[arg]));
        expected.push_back(read_file(argv[arg + 1]));
        if (inputs.back().size() < 32 || expected.back().empty())
            throw std::runtime_error("empty or short fixture picture");
    }
    if (!capture || pcm.size() != pcm_frame_bytes * inputs.size())
        throw std::runtime_error("invalid capture or macroblock oracle extent");

    const std::vector<uint8_t> truncated(inputs[0].begin(), inputs[0].begin() + inputs[0].size() / 2);
    Vprores_transcode_axi dut;
    Axi256Memory memory(frame_base, 32 * 1024 * 1024);
    memory.stress = true;
    enum class Phase { truncated, flush, valid };
    Phase phase = Phase::truncated;
    size_t packet = 0, sent = 0, picture = 0, pcm_at = 0, stream_at = 0, total_avc = 0;
    uint64_t checked_start = 0, last_picture = 0, initial_writes = 0;
    std::array<uint64_t, activity_names.size()> activity_cycles{};
    unsigned commits = 0, run_state = 0, run_length = 0;
    size_t wire_bytes = 0;
    bool pending = false, saw_error = false;
    for (uint64_t cycle = 0; cycle < 50'000'000 * (inputs.size() + 1) && picture < inputs.size(); ++cycle) {
        dut.clk = 0;
        dut.reset = cycle < 8;
        dut.soft_reset = phase == Phase::flush;
        const auto* input = phase == Phase::truncated ? &truncated :
            phase == Phase::valid && packet < inputs.size() ? &inputs[packet] : nullptr;
        const bool has_byte = !dut.reset && input && sent < input->size();
        dut.in_valid = has_byte && (pending || cycle % 7 != 2);
        dut.in_data = has_byte ? (*input)[sent] : 0;
        dut.in_last = has_byte && sent + 1 == input->size();
        dut.byte_ready = cycle % 13 != 6 && cycle % 257 >= 11;
        dut.eval();
        memory.drive(dut, cycle);
        dut.eval();

        if (!dut.reset) {
            pending = dut.in_valid && !dut.in_ready;
            if (dut.in_valid && dut.in_ready && ++sent == input->size() && phase == Phase::valid) {
                ++packet;
                sent = 0;
            }
            if (phase != Phase::valid) {
                if ((dut.byte_valid && (!strip_test || dut.byte_last)) ||
                    (!strip_test && dut.decoded_accept) || dut.picture_committed)
                    throw std::runtime_error("truncated input published a picture");
                if (phase == Phase::truncated && dut.error && sent == truncated.size()) {
                    saw_error = true;
                    phase = Phase::flush;
                } else if (phase == Phase::flush && dut.soft_reset_done) {
                    phase = Phase::valid;
                    sent = 0;
                    checked_start = cycle;
                    last_picture = cycle;
                    initial_writes = memory.count.written_bytes;
                }
            } else {
                if (dut.error) throw std::runtime_error("codec error after recovery");
                for (size_t bit = 0; bit < activity_names.size(); ++bit)
                    activity_cycles[bit] += (dut.profile_activity >> bit) & 1;
                if (dut.picture_committed) ++commits;
                if (dut.decoded_accept) {
                    for (unsigned lane = 0; lane < 4; ++lane) {
                        verify_byte(pcm, pcm_at, uint8_t(dut.decoded_data >> (8 * lane)), "PCM order");
                        ++pcm_at;
                    }
                }
                if (dut.byte_valid && dut.byte_ready) {
                    ++wire_bytes;
                    const auto data = uint8_t(dut.byte_data);
                    unsigned count = 1;
                    if (packed_test) {
                        if (run_state == 1) {
                            if (!data) throw std::runtime_error("empty packed run");
                            run_length = data;
                            run_state = 2;
                            count = 0;
                        } else if (run_state == 2) {
                            count = run_length;
                            run_state = 0;
                        } else if (data == 255) {
                            run_state = 1;
                            count = 0;
                        }
                    }
                    for (unsigned i = 0; i < count; ++i) {
                        verify_byte(expected[picture], stream_at++, data, "AVC stream");
                        capture.put(char(data));
                    }
                    total_avc += count;
                    if (bool(dut.byte_last) != (stream_at == expected[picture].size()) || !dut.keyframe)
                        throw std::runtime_error("incorrect AVC access-unit boundary or type");
                    if (dut.byte_last) {
                        std::cout << "picture=" << picture + 1 << " avc_bytes=" << stream_at
                                  << " wire_bytes=" << wire_bytes << " cycles_since_previous_picture=" << cycle - last_picture << '\n';
                        std::cout << "activity_cycles picture=" << picture + 1;
                        for (size_t bit = 0; bit < activity_names.size(); ++bit)
                            std::cout << ' ' << activity_names[bit] << '=' << activity_cycles[bit];
                        std::cout << '\n';
                        activity_cycles.fill(0);
                        last_picture = cycle;
                        stream_at = 0;
                        wire_bytes = 0;
                        ++picture;
                    }
                }
            }
            memory.sample(dut, cycle);
        }
        dut.clk = 1;
        dut.eval();
    }
    if (packed_test) {
        if (dut.trace_seen != 3)
            throw std::runtime_error("Boat block trace was not populated");
        std::ofstream trace(std::string(argv[2]) + ".trace", std::ios::binary);
        auto write_word = [&trace](uint32_t data) {
            for (unsigned byte = 0; byte < 4; ++byte) trace.put(char(data >> (byte * 8)));
        };
        write_word(dut.trace_seen);
        for (unsigned index = 0; index < 64; ++index) {
            dut.trace_index = index;
            dut.eval();
            write_word(dut.trace_word);
        }
        if (!trace) throw std::runtime_error("cannot write block trace");
    }
    dut.final();
    if (!saw_error || packet != inputs.size() || picture != inputs.size() ||
        pcm_at != pcm.size() || commits != picture || !memory.idle() || !capture ||
        memory.count.written_bytes - initial_writes != (strip_test ? 0 : hd_frame_bytes * picture))
        throw std::runtime_error("incomplete joined replay");
    std::cout << "JOINED_PRORES_AVC_PASS pictures=" << picture << " pcm_bytes=" << pcm_at
              << " avc_bytes=" << total_avc << " cycles=" << last_picture - checked_start
              << " truncated_input_recovered=1\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
