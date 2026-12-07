// SPDX-License-Identifier: 0BSD
#include "Vavant_prores_luma_transform_tb.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
constexpr unsigned width = 1920, height = 1080;
constexpr unsigned tiles_x = width / 32, tiles_y = (height + 31) / 32;
constexpr unsigned groups = tiles_x * tiles_y * 8;
using Coefficients = std::array<int, 8>;
struct Quantizer {
    unsigned qindex;
    int step;
};
constexpr Quantizer quantizers[] = {{228, 1087}, {166, 341}, {230, 1129}, {170, 366}, {225, 1026}};

std::vector<uint8_t> read(const std::string& file) {
    std::ifstream stream(file, std::ios::binary);
    if (!stream) throw std::runtime_error("cannot open " + file);
    return {std::istreambuf_iterator<char>(stream), std::istreambuf_iterator<char>()};
}

std::vector<Coefficients> project(const std::vector<uint8_t>& raster) {
    std::array<std::array<int, 32>, 8> basis{};
    for (unsigned f = 0; f < 8; ++f)
        for (unsigned x = 0; x < 32; ++x)
            basis[f][x] = std::lround(4096 * std::sqrt((f == 0 ? 1.0 : 2.0) / 32) *
                                      std::cos(std::acos(-1.0) * f * (x + 0.5) / 32));
    std::vector<Coefficients> result(groups);
    for (unsigned ty = 0; ty < tiles_y; ++ty) {
        for (unsigned tx = 0; tx < tiles_x; ++tx) {
            std::array<Coefficients, 32> horizontal{};
            for (unsigned y = 0; y < 32; ++y) {
                const unsigned row = std::min(ty * 32 + y, height - 1);
                for (unsigned x = 0; x < 32; ++x) {
                    const int pixel = raster[row * width + tx * 32 + x] - 128;
                    for (unsigned f = 0; f < 8; ++f) horizontal[y][f] += pixel * basis[f][x];
                }
            }
            for (unsigned fy = 0; fy < 8; ++fy) {
                auto& coefficients = result[(ty * tiles_x + tx) * 8 + fy];
                for (unsigned fx = 0; fx < 8; ++fx) {
                    int64_t sum = 1 << 23;
                    for (unsigned y = 0; y < 32; ++y)
                        sum += int64_t(horizontal[y][fx]) * basis[fy][y];
                    constexpr int denominator = 1 << 24;
                    coefficients[fx] = sum >= 0 ? sum / denominator : -((-sum + denominator - 1) / denominator);
                }
            }
        }
    }
    return result;
}

template<unsigned bits, std::size_t word_count>
int unpack(const VlWide<word_count>& words, unsigned lane) {
    constexpr int modulus = 1 << bits;
    const unsigned bit = lane * bits;
    uint64_t value = words[bit / 32];
    if (bit % 32 + bits > 32) value |= uint64_t(words[bit / 32 + 1]) << 32;
    const int field = (value >> (bit % 32)) & (modulus - 1);
    return field >= modulus / 2 ? field - modulus : field;
}

void replay(Vavant_prores_luma_transform_tb& dut, const std::string& packet_path,
            const std::string& raster_path, Quantizer quantizer, bool stalls) {
    const auto packet = read(packet_path), raster = read(raster_path);
    if (packet.empty() || raster.size() != width * height * 3 / 2)
        throw std::runtime_error("expected a ProRes packet and one 1080p NV12 picture");
    const auto expected = project(raster);
    std::vector<Coefficients> captured(groups);
    std::vector<bool> seen(groups), seen_levels(groups), seen_pixels(width * height / 4);
    unsigned position = 0, outputs = 0, level_outputs = 0, scaled_groups = 0, completed = 0;
    unsigned output_stall = 0, scaler_stall = 0, last_input = 0, decoder_completion = 0;
    unsigned input_starved = 0, input_blocked = 0, decoder_stall = 0;
    constexpr std::array activity_names = {"entropy_lane_0", "entropy_lane_1", "entropy_lane_2",
                                           "reconstruct_active", "reconstruct_waiting"};
    std::array<unsigned, activity_names.size()> activity_cycles{};
    bool pending = false, paused = false, levels_paused = false;
    unsigned paused_x = 0, paused_y = 0, paused_fy = 0;
    Coefficients paused_coefficients{};
    std::array<unsigned, 3> paused_level_position{};
    Coefficients paused_levels{};
    for (unsigned cycle = 0; cycle < 50'000'000; ++cycle) {
        dut.clk = 0;
        dut.reset = cycle < 8;
        dut.in_valid = !dut.reset && position < packet.size() && (!stalls || pending || cycle % 7 != 2);
        dut.in_data = dut.in_valid ? packet[position] : 0;
        dut.in_last = dut.in_valid && position + 1 == packet.size();
        dut.qindex = quantizer.qindex;
        dut.coefficient_ready = !stalls || cycle % 1024 >= 300;
        dut.eval();
        if (!dut.qindex_supported) throw std::runtime_error("unrecognized luma quantizer");
        pending = dut.in_valid && !dut.in_ready;
        if (!dut.reset && position < packet.size() && !dut.in_valid && dut.in_ready) ++input_starved;
        if (pending) ++input_blocked;
        if (dut.decoder_stall) ++decoder_stall;
        if (!dut.reset)
            for (unsigned bit = 0; bit < activity_cycles.size(); ++bit)
                activity_cycles[bit] += (dut.profile_activity >> bit) & 1;
        if (dut.in_valid && dut.in_ready) {
            ++position;
            last_input = cycle;
        }
        if (dut.scaled_accept) {
            const unsigned x = dut.scaled_x, y = dut.scaled_y;
            if (x >= width || y >= height || x % 4 || seen_pixels[(y * width + x) / 4])
                throw std::runtime_error("invalid or duplicate scaled coordinates");
            seen_pixels[(y * width + x) / 4] = true;
            ++scaled_groups;
            for (unsigned lane = 0; lane < 4; ++lane)
                if (((dut.scaled_data >> (lane * 8)) & 255) != raster[y * width + x + lane])
                    throw std::runtime_error("scaler differs from independent NV12 raster");
        }
        if (dut.scaled_stall) ++scaler_stall;
        if (dut.bad_frame || (dut.status_valid && dut.status != 0))
            throw std::runtime_error("ProRes decoder rejected fixture");
        if (dut.status_valid) {
            ++completed;
            decoder_completion = cycle;
        }
        Coefficients actual{};
        if (dut.coefficient_valid)
            for (unsigned lane = 0; lane < 8; ++lane) actual[lane] = unpack<14>(dut.coefficients, lane);
        if (paused && (!dut.coefficient_valid || dut.tile_x != paused_x || dut.tile_y != paused_y ||
                       dut.frequency_y != paused_fy || actual != paused_coefficients))
            throw std::runtime_error("coefficient changed while stalled");
        paused = dut.coefficient_valid && !dut.projection_ready;
        if (paused) {
            paused_x = dut.tile_x;
            paused_y = dut.tile_y;
            paused_fy = dut.frequency_y;
            paused_coefficients = actual;
        }
        if (dut.coefficient_valid && dut.projection_ready) {
            const unsigned x = dut.tile_x, y = dut.tile_y, fy = dut.frequency_y;
            if (x >= tiles_x || y >= tiles_y) throw std::runtime_error("invalid coefficient coordinates");
            const unsigned index = (y * tiles_x + x) * 8 + fy;
            if (seen[index] || actual != expected[index]) {
                throw std::runtime_error("duplicate or mismatched coefficient row at tile " +
                    std::to_string(x) + "," + std::to_string(y) + " frequency " + std::to_string(fy));
            }
            seen[index] = true;
            captured[index] = actual;
            ++outputs;
        }
        const std::array<unsigned, 3> level_position{dut.level_tile_x, dut.level_tile_y, dut.level_frequency_y};
        Coefficients levels{};
        if (dut.level_valid)
            for (unsigned lane = 0; lane < 8; ++lane) levels[lane] = unpack<9>(dut.levels, lane);
        if (levels_paused && (!dut.level_valid || level_position != paused_level_position || levels != paused_levels))
            throw std::runtime_error("quantized level changed while stalled");
        levels_paused = dut.level_valid && !dut.coefficient_ready;
        if (levels_paused) {
            ++output_stall;
            paused_level_position = level_position;
            paused_levels = levels;
        }
        if (dut.level_valid && dut.coefficient_ready) {
            const auto [x, y, fy] = level_position;
            if (x >= tiles_x || y >= tiles_y) throw std::runtime_error("invalid quantized coordinates");
            const unsigned index = (y * tiles_x + x) * 8 + fy;
            if (seen_levels[index]) throw std::runtime_error("duplicate quantized row");
            for (unsigned fx = 0; fx < 8; ++fx) {
                const int coefficient = expected[index][fx];
                const int magnitude = (std::abs(coefficient) * 8 + quantizer.step / 2) / quantizer.step;
                const int level = fx == 0 && fy == 0 ? 0 : (coefficient < 0 ? -magnitude : magnitude);
                if (levels[fx] != level) throw std::runtime_error("mismatched luma AC level");
            }
            seen_levels[index] = true;
            ++level_outputs;
        }
        dut.clk = 1;
        dut.eval();
        if (completed == 1 && level_outputs == groups) {
            if (position != packet.size() || scaled_groups != width * height / 4 ||
                outputs != groups || (stalls && !output_stall))
                throw std::runtime_error("incomplete source, raster, or stall coverage");
            const char* dump_directory = std::getenv("AVANT_COEFFICIENT_DIR");
            if (stalls && dump_directory) {
                const auto filename = std::filesystem::path(dump_directory) /
                    (std::filesystem::path(packet_path).stem().string() + ".dct");
                std::ofstream dump(filename, std::ios::binary);
                for (const auto& row : captured) {
                    for (int coefficient : row) {
                        const auto bits = static_cast<uint16_t>(coefficient);
                        dump.put(static_cast<char>(bits & 255));
                        dump.put(static_cast<char>(bits >> 8));
                    }
                }
                dump.close();
                if (!dump) throw std::runtime_error("cannot save coefficients to " + filename.string());
            }
            std::cout << "AVANT_PRORES_LUMA_TRANSFORM_PASS packet=" << packet_path << " stalls=" << stalls
                      << " input_bytes=" << position << " scaled_luma_samples=" << scaled_groups * 4
                      << " coefficients=" << outputs * 8 << " ac_levels=" << level_outputs * 63 / 8
                      << " qindex=" << quantizer.qindex << " last_input_cycle=" << last_input
                      << " decoder_completion_cycle=" << decoder_completion << " final_cycle=" << cycle
                      << " input_starved_cycles=" << input_starved << " input_blocked_cycles=" << input_blocked
                      << " decoder_stall_cycles=" << decoder_stall << " scaler_stall_cycles=" << scaler_stall
                      << " output_stall_cycles=" << output_stall;
            for (unsigned bit = 0; bit < activity_cycles.size(); ++bit)
                std::cout << ' ' << activity_names[bit] << "_cycles=" << activity_cycles[bit];
            std::cout << std::endl;
            return;
        }
    }
    throw std::runtime_error("timed out waiting for full-frame coefficients");
}
}  // namespace

int main(int argc, char** argv) try {
    if (argc < 3 || argc % 2 == 0)
        throw std::runtime_error("usage: transform_test packet.prores reference.nv12 [...]");
    Vavant_prores_luma_transform_tb dut;
    for (int i = 1; i < argc; i += 2) {
        const auto quantizer = quantizers[((i - 1) / 2) % std::size(quantizers)];
        replay(dut, argv[i], argv[i + 1], quantizer, false);
        replay(dut, argv[i], argv[i + 1], quantizer, true);
    }
    dut.final();
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
