#include "Vav1_dc_live_camera_tile.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
constexpr int width = 1920, height = 1080, frame_bytes = width * height * 3 / 2;
constexpr int luma_bytes = width * height, chroma_bytes = luma_bytes / 4;
constexpr int tile_columns = 30, rows = 34, columns = 2 * tile_columns;
using Bytes = std::vector<uint8_t>;

void require(bool condition, const char *message) {
    if (!condition) throw std::runtime_error(message);
}

struct Cell {
    bool written = false;
    int dc_sign = 0;
};

struct Coverage {
    uint64_t visible_samples = 0, recon_stalls = 0, summary_stalls = 0, byte_stalls = 0;
    uint64_t pixels_first = 0, summary_first = 0, opposite_bottom_signs = 0;
};

class Bench {
    Vav1_dc_live_camera_tile dut;
    Bytes reconstructed = Bytes(frame_bytes);
    std::array<std::array<Cell, rows * columns>, 3> history;
    uint64_t cycles = 0;
    Coverage coverage;

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        require(!dut.tile_error, "live camera tile reported a fault");
        ++cycles;
    }

    template<typename Check> void wait(Check check) {
        dut.eval();
        for (unsigned guard = 0; !check(); ++guard) {
            require(guard < 65536, "live camera tile timed out");
            tick();
        }
    }

    static int pixel_index(int p, int row, int col) {
        return p == 0 ? row * width + col : luma_bytes + (p - 1) * chroma_bytes + row * (width / 2) + col;
    }

    static uint8_t source_pixel(const Bytes &nv12, int p, int row, int col) {
        return p == 0 ? nv12[row * width + col] : nv12[luma_bytes + row * width + 2 * col + (p - 1)];
    }

    void encode_block(const Bytes &nv12, const Bytes &expected, int tile, int leaf, int p) {
        const int quadrant = leaf % 4, sb = leaf / 4;
        const int x = 2 * (sb % 15) + quadrant % 2;
        const int y = 2 * (sb / 15) + quadrant / 2;
        const int global_x = tile * tile_columns + x;
        const int size = p == 0 ? 32 : 16, plane_height = p == 0 ? height : height / 2;
        const int origin_x = global_x * size, origin_y = y * size;
        const int index = y * columns + global_x;
        auto &cell = history[p][index];
        require(!cell.written && (!x || history[p][index - 1].written) &&
                (!y || history[p][index - columns].written), "reconstruction used a stale or future border");
        if (y == rows - 1 && x) {
            const int above = history[p][index - columns].dc_sign;
            const int left = history[p][index - 1].dc_sign;
            coverage.opposite_bottom_signs += above != 0 && above == -left;
        }

        dut.top_border = {};
        dut.left_border = {};
        for (int i = 0; i < size; ++i) {
            const int visible_y = std::min(origin_y + i, plane_height - 1);
            if (y) {
                const uint32_t value = reconstructed[pixel_index(p, origin_y - 1, origin_x + i)];
                dut.top_border[i / 4] |= value << (8 * (i % 4));
            }
            if (x) {
                const uint32_t value = reconstructed[pixel_index(p, visible_y, origin_x - 1)];
                dut.left_border[i / 4] |= value << (8 * (i % 4));
            }
        }
        dut.border_valid = 1;
        wait([&] { return dut.border_ready; });
        require(dut.block_x == x && dut.block_y == y && dut.block_plane == p,
                "live writer requested the wrong leaf or plane");
        tick();
        dut.border_valid = 0;

        const int samples = size * size;
        const int retire_test = (leaf + p) % 7;
        int submitted = 0, received = 0, dc_sign = 0;
        bool pixel_pending = false, summarized = false;
        bool stalled_recon = false, stalled_summary = false;
        uint32_t saved_pixels = 0, saved_summary = 0;
        for (unsigned guard = 0; received != samples || !summarized; ++guard) {
            require(guard < 65536, "live transform did not retire");
            if (!pixel_pending && submitted != samples && (guard + leaf) % 9 != 2) {
                const int row = std::min(origin_y + submitted / size, plane_height - 1);
                const int col = origin_x + submitted % size;
                dut.samples = 0;
                for (int byte = 0; byte < 4; ++byte)
                    dut.samples |= uint32_t(source_pixel(nv12, p, row, col + byte)) << (8 * byte);
                pixel_pending = true;
            }
            dut.pixel_valid = pixel_pending;
            dut.recon_ready = guard % 11 != 4 && (retire_test != 0 || summarized);
            dut.summary_ready = guard % 5 != 1 && (retire_test != 1 || received == samples);
            dut.eval();
            require(dut.block_x == x && dut.block_y == y && dut.block_plane == p,
                    "live writer advanced before both results retired");
            if (dut.pixel_valid && dut.pixel_ready) {
                submitted += 4;
                pixel_pending = false;
            }
            if (stalled_summary)
                require(dut.summary_valid && (dut.summary_dc | (uint32_t(dut.summary_nonzero) << 21)) == saved_summary,
                        "stalled summary changed");
            if (dut.summary_valid) {
                require(!summarized && (dut.summary_nonzero || dut.summary_dc == 0), "invalid transform summary");
                if (dut.summary_ready) {
                    if (retire_test == 0) require(received == 0, "summary could not retire before pixels");
                    if (retire_test == 1) require(received == samples, "pixels could not retire before summary");
                    coverage.summary_first += received != samples;
                    dc_sign = dut.summary_dc == 0 ? 0 : dut.summary_dc >= (1u << 20) ? -1 : 1;
                    summarized = true;
                }
            }
            stalled_summary = dut.summary_valid && !dut.summary_ready;
            saved_summary = dut.summary_dc | (uint32_t(dut.summary_nonzero) << 21);
            coverage.summary_stalls += stalled_summary;
            if (stalled_recon)
                require(dut.recon_valid && dut.recon_pixels == saved_pixels, "stalled reconstruction changed");
            if (dut.recon_valid) {
                require(received < samples && dut.recon_y == received / size && dut.recon_x == received % size &&
                        dut.recon_last == (received + 4 == samples), "unexpected reconstructed pixel coordinates");
                if (dut.recon_ready) {
                    const int row = origin_y + dut.recon_y, col = origin_x + dut.recon_x;
                    if (row < plane_height) {
                        for (int byte = 0; byte < 4; ++byte) {
                            const int offset = pixel_index(p, row, col + byte);
                            const uint8_t value = dut.recon_pixels >> (8 * byte);
                            require(value == expected[offset], "visible reconstruction differs from independent decode");
                            reconstructed[offset] = value;
                            ++coverage.visible_samples;
                        }
                    }
                    if (dut.recon_last && !summarized) ++coverage.pixels_first;
                    received += 4;
                }
            }
            stalled_recon = dut.recon_valid && !dut.recon_ready;
            saved_pixels = dut.recon_pixels;
            coverage.recon_stalls += stalled_recon;
            tick();
        }
        require(submitted == samples && !pixel_pending, "plane completed before source samples retired");
        dut.pixel_valid = 0;
        cell = {true, dc_sign};
    }

    void encode_tile(const Bytes &nv12, const Bytes &expected, const Bytes &expected_tile, int frame, int tile) {
        const auto started = cycles;
        const auto before = coverage;
        dut.tile_init_valid = 1;
        wait([&] { return dut.tile_init_ready; });
        tick();
        dut.tile_init_valid = 0;
        for (int leaf = 0; leaf < tile_columns * rows; ++leaf)
            for (int plane = 0; plane < 3; ++plane)
                encode_block(nv12, expected, tile, leaf, plane);
        wait([&] { return dut.out_valid; });
        const auto draining = cycles;
        const unsigned length = dut.tile_length;
        require(length == expected_tile.size(), "live tile byte length differs from sealed q120 tile");
        for (unsigned byte = 0; byte < length; ++byte) {
            require(dut.out_last == (byte + 1 == length), "live tile output terminated early");
            require(dut.out_valid && dut.out_byte == expected_tile[byte], "live encoded tile differs from sealed q120 tile");
            dut.out_ready = 0;
            for (unsigned stall = 0; stall < (byte + 1) % 4; ++stall) {
                tick();
                require(dut.out_valid && dut.out_byte == expected_tile[byte] && dut.tile_length == length &&
                        dut.out_last == (byte + 1 == length), "live tile output changed under stall");
                ++coverage.byte_stalls;
            }
            dut.out_ready = 1;
            tick();
        }
        dut.out_ready = 0;
        dut.eval();
        require(dut.tile_init_ready && !dut.out_valid, "live tile did not retire after final byte");
        std::cout << frame << ' ' << tile << ' ' << length << ' ' << draining - started << ' ' << cycles - draining
                  << ' ' << coverage.visible_samples - before.visible_samples << ' ' << coverage.recon_stalls - before.recon_stalls
                  << ' ' << coverage.summary_stalls - before.summary_stalls << ' ' << coverage.byte_stalls - before.byte_stalls
                  << ' ' << coverage.pixels_first - before.pixels_first << ' ' << coverage.summary_first - before.summary_first
                  << ' ' << coverage.opposite_bottom_signs - before.opposite_bottom_signs << '\n';
    }

public:
    Bench() {
        dut.clk = 0;
        dut.rst = 1;
        dut.tile_init_valid = 0;
        dut.tile_enable_update = 1;
        dut.border_valid = 0;
        dut.pixel_valid = 0;
        dut.recon_ready = 0;
        dut.summary_ready = 0;
        dut.out_ready = 0;
        dut.eval();
        tick();
        dut.rst = 0;
    }

    void run(std::istream &source, std::istream &reference, const std::filesystem::path &tiles, int pictures) {
        Bytes nv12(frame_bytes), expected(frame_bytes);
        for (int frame = 0; frame < pictures; ++frame) {
            require(bool(source.read(reinterpret_cast<char *>(nv12.data()), frame_bytes)), "incomplete scaler picture");
            require(bool(reference.read(reinterpret_cast<char *>(expected.data()), frame_bytes)), "incomplete reference picture");
            history = {};
            for (int tile = 0; tile < 2; ++tile) {
                const auto name = "frame-" + std::to_string(frame) + "-tile-" + std::to_string(tile) + ".bin";
                std::ifstream stream(tiles / name, std::ios::binary);
                require(bool(stream), "missing sealed q120 tile bytes");
                Bytes bytes{std::istreambuf_iterator<char>(stream), std::istreambuf_iterator<char>()};
                require(!bytes.empty(), "empty sealed q120 tile");
                encode_tile(nv12, expected, bytes, frame, tile);
            }
            require(reconstructed == expected, "reconstructed picture has a missing plane or sample");
        }
        require(coverage.pixels_first && coverage.summary_first && coverage.opposite_bottom_signs,
                "camera replay missed a required retirement or cropped-edge case");
        dut.final();
    }
};
}

int main(int argc, char **argv) try {
    if (argc != 5) return 2;
    std::ifstream source(argv[1], std::ios::binary), reference(argv[2], std::ios::binary);
    require(source && reference, "missing scaler input or independently decoded reference");
    Bench().run(source, reference, argv[3], std::stoi(argv[4]));
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
