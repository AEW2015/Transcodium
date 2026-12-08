#include "Vav1_camera_overlap_tb.h"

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
constexpr int width = 1920, height = 1080, luma_bytes = width * height, chroma_bytes = luma_bytes / 4;
constexpr int frame_bytes = luma_bytes + 2 * chroma_bytes;
using Bytes = std::vector<uint8_t>;

void require(bool okay, const char *message) {
    if (!okay) throw std::runtime_error(message);
}

struct Progress {
    int size = 0, sent = 0, received = 0;
    bool admitted = false, pending = false, summarized = false;
    uint64_t started = 0, input_done = 0, quantized = 0, reconstructed = 0, entropy_done = 0;
    uint64_t waiting = 0;
};

int planar_index(int plane, int row, int col) {
    return plane == 0 ? row * width + col :
                        luma_bytes + (plane - 1) * chroma_bytes + row * (width / 2) + col;
}

uint32_t input_sample(const Bytes &source, int plane, int row, int col) {
    return plane == 0 ? source[row * width + col] :
                        source[luma_bytes + row * width + 2 * col + plane - 1];
}

class Bench {
    Vav1_camera_overlap_tb dut;
    uint64_t cycles = 0;
    Bytes reconstructed = Bytes(frame_bytes);
    bool stall;

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
        require(!dut.tile_error, "tile engine raised an error");
    }

    template<typename Check> void wait(Check check) {
        dut.eval();
        for (unsigned guard = 0; !check(); ++guard) {
            require(guard < 65536, "camera overlap ready wait timed out");
            tick();
        }
    }

    void leaf(const Bytes &source, const Bytes &expected, int tile, int index,
              std::array<std::array<uint64_t, 6>, 3> &profile) {
        const int sb = index / 4, quadrant = index % 4;
        const int block_x = 2 * (sb % 15) + quadrant % 2;
        const int block_y = 2 * (sb / 15) + quadrant / 2;
        const int global_x = 30 * tile + block_x;
        std::array<Progress, 3> states{};
        for (int p = 0; p < 3; ++p) {
            const int size = states[p].size = p == 0 ? 32 : 16;
            const int x = global_x * size, y = block_y * size;
            const int plane_height = p == 0 ? height : height / 2;
            dut.top_border[p] = {};
            dut.left_border[p] = {};
            for (int sample = 0; sample < size; ++sample) {
                if (block_y)
                    dut.top_border[p][sample / 4] |= uint32_t(reconstructed[planar_index(p, y - 1, x + sample)])
                                                    << (8 * (sample % 4));
                if (block_x)
                    dut.left_border[p][sample / 4] |= uint32_t(reconstructed[
                        planar_index(p, std::min(y + sample, plane_height - 1), x - 1)]) << (8 * (sample % 4));
            }
        }
        for (unsigned guard = 0; ; ++guard) {
            require(guard < 65536, "camera leaf timed out");
            dut.border_valid = dut.pixel_valid = dut.recon_ready = dut.summary_ready = 0;
            for (int p = 0; p < 3; ++p) {
                auto &plane = states[p];
                const int area = plane.size * plane.size;
                const int h = p == 0 ? height : height / 2;
                const int retire_order = index % 7;
                if (!plane.admitted) dut.border_valid |= 1 << p;
                if (plane.admitted && plane.sent < area && !plane.pending && (!stall || (guard + p) % 9 != 2)) {
                    const int row = std::min(block_y * plane.size + plane.sent / plane.size, h - 1);
                    const int col = global_x * plane.size + plane.sent % plane.size;
                    dut.samples[p] = 0;
                    for (int byte = 0; byte < 4; ++byte)
                        dut.samples[p] |= input_sample(source, p, row, col + byte) << (8 * byte);
                    plane.pending = true;
                }
                if (plane.pending) dut.pixel_valid |= 1 << p;
                if (!stall || ((guard + p) % 11 != 4 && (retire_order != 0 || plane.summarized)))
                    dut.recon_ready |= 1 << p;
                if (!stall || ((guard + p) % 5 != 1 && (retire_order != 1 || plane.received == area)))
                    dut.summary_ready |= 1 << p;
            }
            dut.eval();
            int completed = 0;
            for (int p = 0; p < 3; ++p) {
                auto &plane = states[p];
                const int size = plane.size, area = size * size;
                const unsigned mask = 1u << p;
                if ((dut.border_valid & dut.border_ready) & mask) {
                    require(dut.block_x == block_x && dut.block_y == block_y, "plane started the wrong leaf");
                    plane.admitted = true;
                    plane.started = cycles;
                }
                if ((dut.pixel_valid & dut.pixel_ready) & mask) {
                    plane.sent += 4;
                    plane.pending = false;
                    if (plane.sent == area) plane.input_done = cycles;
                }
                if (dut.quantized_last_seen & mask) plane.quantized = cycles;
                if (dut.symbol_waiting & mask) ++plane.waiting;
                if ((dut.recon_valid & dut.recon_ready) & mask) {
                    require(plane.admitted && dut.recon_x[p] == plane.received % size &&
                            dut.recon_y[p] == plane.received / size && plane.received < area,
                            "reconstruction coordinates differ");
                    const int row = block_y * size + dut.recon_y[p], col = global_x * size + dut.recon_x[p];
                    if (row < (p == 0 ? height : height / 2)) {
                        for (int byte = 0; byte < 4; ++byte) {
                            const int offset = planar_index(p, row, col + byte);
                            const uint8_t actual = dut.recon_pixels[p] >> (8 * byte);
                            require(actual == expected[offset], "decoded reconstruction differs");
                            reconstructed[offset] = actual;
                        }
                    }
                    plane.received += 4;
                    require(bool(dut.recon_last & mask) == (plane.received == area), "bad reconstruction end");
                    if (plane.received == area) plane.reconstructed = cycles;
                }
                if ((dut.summary_valid & dut.summary_ready) & mask) {
                    require(!plane.summarized && ((dut.summary_nonzero & mask) || dut.summary_dc[p] == 0),
                            "bad block summary");
                    plane.summarized = true;
                    plane.entropy_done = cycles;
                }
                completed += plane.summarized && plane.received == area;
            }
            tick();
            if (completed == 3) break;
        }
        dut.border_valid = dut.pixel_valid = 0;
        for (int p = 0; p < 3; ++p) {
            const auto &plane = states[p];
            auto &counts = profile[p];
            require(plane.input_done >= plane.started && plane.quantized > plane.input_done &&
                    plane.reconstructed >= plane.quantized && plane.entropy_done >= plane.quantized,
                    "missing stage boundary");
            counts[0] += plane.input_done - plane.started;
            counts[1] += plane.quantized - plane.input_done;
            counts[2] += plane.reconstructed - plane.quantized;
            counts[3] += plane.entropy_done - plane.quantized;
            counts[4] += plane.waiting;
            counts[5] += plane.started - states[0].started;
        }
    }

    void tile(const Bytes &nv12, const Bytes &expected, const Bytes &tile_bytes, int frame, int tile_no) {
        const auto start = cycles;
        std::array<std::array<uint64_t, 6>, 3> profile{};
        dut.tile_init_valid = 1;
        wait([&] { return dut.tile_init_ready; });
        tick();
        dut.tile_init_valid = 0;
        for (int index = 0; index < 1020; ++index) leaf(nv12, expected, tile_no, index, profile);
        wait([&] { return dut.out_valid; });
        const auto drain = cycles;
        require(dut.tile_length == tile_bytes.size(), "encoded tile byte length differs");
        for (unsigned i = 0; i < tile_bytes.size(); ++i) {
            require(dut.out_valid && dut.out_byte == tile_bytes[i] && dut.out_last == (i + 1 == tile_bytes.size()),
                    "encoded tile differs");
            if (stall) {
                dut.out_ready = 0;
                for (unsigned delay = 0; delay < (i + 1) % 4; ++delay) {
                    tick();
                    require(dut.out_valid && dut.out_byte == tile_bytes[i], "stalled byte changed");
                }
            }
            dut.out_ready = 1;
            tick();
        }
        dut.out_ready = 0;
        dut.eval();
        require(dut.tile_init_ready, "failed to retire tile");
        std::cout << frame << ' ' << tile_no << ' ' << tile_bytes.size() << ' ' << drain - start << ' ' << cycles - drain;
        for (const auto &plane : profile)
            for (auto value : plane) std::cout << ' ' << value;
        std::cout << std::endl;
    }

public:
    explicit Bench(bool stalled) : stall(stalled) {
        dut.clk = 0;
        dut.rst = 1;
        dut.tile_init_valid = dut.out_ready = 0;
        dut.border_valid = dut.pixel_valid = dut.recon_ready = dut.summary_ready = 0;
        dut.eval();
        tick();
        dut.rst = 0;
    }

    void run(std::istream &source, std::istream &reference, const std::filesystem::path &fixtures, int frames) {
        Bytes nv12(frame_bytes), expected(frame_bytes);
        for (int frame = 0; frame < frames; ++frame) {
            require(bool(source.read(reinterpret_cast<char *>(nv12.data()), frame_bytes)), "incomplete scaler frame");
            require(bool(reference.read(reinterpret_cast<char *>(expected.data()), frame_bytes)), "incomplete reference frame");
            for (int i = 0; i < 2; ++i) {
                const auto name = "frame-" + std::to_string(frame) + "-tile-" + std::to_string(i) + ".bin";
                std::ifstream stream(fixtures / name, std::ios::binary);
                Bytes bytes{std::istreambuf_iterator<char>(stream), std::istreambuf_iterator<char>()};
                require(!bytes.empty(), "missing reference tile");
                tile(nv12, expected, bytes, frame, i);
            }
            require(reconstructed == expected, "missing visible reconstruction");
        }
        dut.final();
    }
};
}

int main(int argc, char **argv) try {
    if (argc != 6) return 2;
    std::ifstream source(argv[1], std::ios::binary), reference(argv[2], std::ios::binary);
    require(source && reference, "missing source or independently decoded reference");
    Bench(std::string(argv[5]) == "stall").run(source, reference, argv[3], std::stoi(argv[4]));
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
