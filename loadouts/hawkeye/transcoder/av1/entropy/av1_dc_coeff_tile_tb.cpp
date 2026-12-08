#ifdef AV1_LIVE_NEIGHBORS
#include "Vav1_dc_live_coeff_tile.h"
#else
#include "Vav1_dc_coeff_tile.h"
#endif
#include "av1_coeff_events_ref.h"

#include <array>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

extern "C" {
void av1_fwd_txfm2d_16x16_c(const int16_t*, int32_t*, int, uint8_t, int);
void av1_fwd_txfm2d_32x32_c(const int16_t*, int32_t*, int, uint8_t, int);
void av1_inv_txfm2d_add_16x16_c(const int32_t*, uint16_t*, int, uint8_t, int);
void av1_inv_txfm2d_add_32x32_c(const int32_t*, uint16_t*, int, uint8_t, int);
int16_t av1_dc_quant_QTX(int, int, int);
int16_t av1_ac_quant_QTX(int, int, int);
}

constexpr int width = 1920, height = 1080, luma_bytes = width * height;
constexpr int qindex = 100;

#ifdef AV1_LIVE_NEIGHBORS
using Model = Vav1_dc_live_coeff_tile;
struct CropBlock {
    std::array<uint8_t, 1024> pixels{};
    int dc = 0;
    bool nonzero = false, ready = false;
};
#else
using Model = Vav1_dc_coeff_tile;
#endif

static void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

struct Events {
    std::ostream& output;
    bool size32;
    unsigned count = 0;
};

static void collect(void* context, int kind, int row, int value, int alphabet, int chroma) {
    auto& record = *static_cast<Events*>(context);
    record.output << "S " << kind << ' ' << record.size32 << ' ' << chroma << ' '
                  << row << ' ' << value << ' ' << alphabet << '\n';
    ++record.count;
}

class Bench {
public:
    Bench() {
        dut.rst = 1;
        dut.tile_init_valid = 0;
        dut.tile_finish_valid = 0;
        dut.border_valid = 0;
        dut.pixel_valid = 0;
        dut.summary_ready = 1;
        dut.out_ready = 0;
        dut.clk = 0;
        dut.eval();
        tick();
        dut.rst = 0;
        dut.top_available = 0;
        dut.left_available = 0;
#ifndef AV1_LIVE_NEIGHBORS
        dut.tile_top = 1;
        dut.tile_left = 1;
#endif
        dut.top_border = {};
        dut.left_border = {};
        dut.tile_base_qindex = qindex;
        dut.dc_qindex = qindex;
        dut.ac_qindex = qindex;
        dut.tile_enable_update = 1;
    }

    void start() {
#ifdef AV1_LIVE_NEIGHBORS
        crop = {};
#endif
        dut.tile_init_valid = 1;
        dut.eval();
        require(dut.tile_init_ready, "tile could not initialize after previous drain");
        tick();
        dut.tile_init_valid = 0;
    }

    unsigned record_block(const uint8_t* frame, int plane, int left, int top, std::ostream& oracle) {
        const int size = plane == 0 ? 32 : 16;
        const int keep = size == 32 ? 20 : 10;
        const int pixels = size * size;
        int prediction = 128, sign_context = 0, skip_context = plane == 0 ? 0 : 7;
#ifdef AV1_LIVE_NEIGHBORS
        const int bx = left / 32, by = top / 32;
        const auto& above = crop[plane][by ? by - 1 : 0][bx];
        const auto& previous = crop[plane][by][bx ? bx - 1 : 0];
        auto& current = crop[plane][by][bx];
        require((!bx || previous.ready) && (!by || above.ready) && !current.ready, "invalid live crop block order");
        dut.block_plane = plane;
        dut.block_x = bx;
        dut.block_y = by;
        dut.top_available = by != 0;
        dut.left_available = bx != 0;
        dut.top_border = {};
        dut.left_border = {};
        int sum = 0;
        for (int i = 0; i < size; ++i) {
            if (by) {
                unsigned value = above.pixels[(size - 1) * size + i];
                dut.top_border[i / 4] |= value << (8 * (i % 4));
                sum += value;
            }
            if (bx) {
                unsigned value = previous.pixels[i * size + size - 1];
                dut.left_border[i / 4] |= value << (8 * (i % 4));
                sum += value;
            }
        }
        const int samples_in_prediction = size * ((bx != 0) + (by != 0));
        if (samples_in_prediction) prediction = (sum + samples_in_prediction / 2) / samples_in_prediction;
        const auto dc_sign = [](int dc) { return (dc > 0) - (dc < 0); };
        const int neighbor_sign = (by ? dc_sign(above.dc) : 0) + (bx ? dc_sign(previous.dc) : 0);
        sign_context = neighbor_sign < 0 ? 1 : neighbor_sign > 0 ? 2 : 0;
        if (plane != 0) skip_context += (by && above.nonzero) + (bx && previous.nonzero);
        const bool summary_first = !bx && !by && plane == 0;
        const bool pixels_first = !bx && !by && plane == 1;
#endif
        std::array<uint8_t, 1024> samples;
        std::array<int16_t, 1024> residual;
        std::array<int32_t, 1024> coefficients, levels;
        std::array<uint16_t, 1024> expected;
        for (int y = 0; y < size; ++y) {
            for (int x = 0; x < size; ++x) {
                const int offset = plane == 0 ? width * (top + y) + left + x :
                                   luma_bytes + width * (top / 2 + y) + left + 2*x + plane - 1;
                samples[y*size+x] = frame[offset];
                residual[y*size+x] = int(samples[y*size+x]) - prediction;
            }
        }
        if (size == 32) av1_fwd_txfm2d_32x32_c(residual.data(), coefficients.data(), size, 0, 8);
        else av1_fwd_txfm2d_16x16_c(residual.data(), coefficients.data(), size, 0, 8);
        const int scale = size == 32 ? 2 : 1;
        for (int i = 0; i < pixels; ++i) {
            const int c = i % size < keep && i / size < keep ? coefficients[i] : 0;
            const int step = i == 0 ? av1_dc_quant_QTX(qindex, 0, 8) : av1_ac_quant_QTX(qindex, 0, 8);
            const int sign = c < 0 ? -1 : 1;
            const int level = (std::abs(c) * scale + step / 2) / step;
            coefficients[i] = sign * (level * step / scale);
            levels[i] = sign * level;
        }
        expected.fill(prediction);
        if (size == 32) av1_inv_txfm2d_add_32x32_c(coefficients.data(), expected.data(), size, 0, 8);
        else av1_inv_txfm2d_add_16x16_c(coefficients.data(), expected.data(), size, 0, 8);

        // The reference function strips its TXB-skip event. Write this block's
        // declared context and EOB result first, then append its exact remaining events.
        std::vector<std::array<int, 5>> capture;
        const auto capture_event = [](void* opaque, int kind, int row, int value, int alphabet, int c) {
            static_cast<std::vector<std::array<int, 5>>*>(opaque)->push_back({kind, row, value, alphabet, c});
        };
        const int eob = av1_reference_coeff_events(size, levels.data(), plane != 0, sign_context, capture_event, &capture);
        require(eob >= 0, "libaom rejected the coefficient block");
        Events events{oracle, size == 32};
        collect(&events, 7, skip_context, eob == 0, 2, plane != 0);
        for (const auto& event : capture) {
            collect(&events, event[0], event[1], event[2], event[3], event[4]);
        }

#ifndef AV1_LIVE_NEIGHBORS
        dut.chroma = plane != 0;
        dut.txb_skip_context = skip_context;
        dut.dc_sign_context = sign_context;
#endif
        dut.frequency_count = keep;
        dut.border_valid = 1;
        await([&] { return dut.border_ready; });
        tick();
        dut.border_valid = 0;
        int sent = 0, received = 0;
        bool summary_seen = false;
        for (unsigned guard = 0; guard < 32768 && (received < pixels || !summary_seen); ++guard) {
            dut.pixel_valid = sent < pixels;
            if (dut.pixel_valid) {
                dut.samples = 0;
                for (int lane = 0; lane < 4; ++lane) dut.samples |= uint32_t(samples[sent + lane]) << (8 * lane);
            }
            dut.recon_ready = guard % 7 != 3;
#ifdef AV1_LIVE_NEIGHBORS
            dut.recon_ready = dut.recon_ready && (!summary_first || summary_seen);
            dut.summary_ready = guard % 5 != 1 && (!pixels_first || received == pixels);
#endif
            dut.eval();
            check_error();
            if (dut.pixel_valid && dut.pixel_ready) sent += 4;
            if (dut.summary_valid) {
                int summary_dc = dut.summary_dc;
                if (summary_dc >= (1 << 20)) summary_dc -= 1 << 21;
                require(!summary_seen && dut.summary_nonzero == (eob != 0) && summary_dc == levels[0],
                        "block coefficient summary differs from libaom");
                if (dut.summary_ready) {
#ifdef AV1_LIVE_NEIGHBORS
                    require(!summary_first || received == 0, "summary waited for reconstructed pixels");
                    require(!pixels_first || received == pixels, "pixel-first summary fence was not exercised");
#endif
                    summary_seen = true;
                }
            }
            if (dut.recon_valid) {
                require(dut.recon_x == received % size && dut.recon_y == received / size &&
                        dut.recon_last == (received + 4 == pixels), "wrong joined reconstruction coordinates");
                for (int lane = 0; lane < 4; ++lane)
                    require(((dut.recon_pixels >> (8 * lane)) & 255) == expected[received + lane],
                            "tile reconstruction differs from libaom");
                if (dut.recon_ready) {
#ifdef AV1_LIVE_NEIGHBORS
                    for (int lane = 0; lane < 4; ++lane) current.pixels[received + lane] = dut.recon_pixels >> (8 * lane);
#endif
                    received += 4;
                }
            }
            tick();
        }
        require(sent == pixels && received == pixels && summary_seen, "coefficient tile block or summary did not retire");
        dut.pixel_valid = 0;
#ifdef AV1_LIVE_NEIGHBORS
        current.dc = levels[0];
        current.nonzero = eob != 0;
        current.ready = true;
#endif
        return events.count;
    }

    void drain(std::ostream& output) {
        dut.tile_finish_valid = 1;
        await([&] { return dut.tile_finish_ready; });
        tick();
        dut.tile_finish_valid = 0;
        unsigned received = 0;
        for (unsigned guard = 0; guard < 65536; ++guard) {
            dut.out_ready = guard % 4 != 0;
            dut.eval();
            check_error();
            bool last = false;
            if (dut.out_valid && dut.out_ready) {
                output.put(static_cast<char>(dut.out_byte));
                ++received;
                last = dut.out_last;
                require(last == (received == dut.tile_length), "wrong end of coded tile");
            }
            tick();
            if (last) return;
        }
        throw std::runtime_error("coded tile did not drain");
    }

    uint64_t cycles = 0;

private:
    Model dut;
#ifdef AV1_LIVE_NEIGHBORS
    std::array<std::array<std::array<CropBlock, 2>, 2>, 3> crop;
#endif

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    void check_error() { require(!dut.tile_error, "RTL coefficient tile reported an error"); }

    template<class Ready> void await(Ready ready) {
        for (unsigned guard = 0; guard < 32768; ++guard) {
            dut.eval();
            check_error();
            if (ready()) return;
            tick();
        }
        throw std::runtime_error("coefficient tile handshake timed out");
    }
};

int main(int argc, char** argv) try {
    require(argc == 4, "expected scaler capture, output prefix and frame count");
    std::ifstream input(argv[1], std::ios::binary);
    const unsigned frames = std::stoul(argv[3]);
    require(input && frames > 0, "missing Blackmagic input");
    Bench bench;
    std::array<uint8_t, luma_bytes * 3 / 2> frame;
    for (unsigned index = 0; index < frames; ++index) {
        input.read(reinterpret_cast<char*>(frame.data()), frame.size());
        require(bool(input), "incomplete Blackmagic NV12 frame");
        const auto prefix = std::string(argv[2]) + std::to_string(index);
        std::ofstream oracle(prefix + ".events"), tile(prefix + ".bin", std::ios::binary);
        require(oracle && tile, "tile outputs could not be opened");
        const uint64_t start = bench.cycles;
        bench.start();
        unsigned symbols = 0;
#ifdef AV1_LIVE_NEIGHBORS
        constexpr std::array<std::array<int, 2>, 4> patches{{{0, 0}, {32, 0}, {0, 32}, {32, 32}}};
#else
        constexpr std::array<std::array<int, 2>, 4> patches{{{0, 0}, {416, 288}, {960, 544}, {1696, 832}}};
#endif
        for (const auto& patch : patches)
            for (int plane = 0; plane < 3; ++plane)
                symbols += bench.record_block(frame.data(), plane, patch[0], patch[1], oracle);
        bench.drain(tile);
        require(oracle && tile, "tile output write failed");
        std::cout << index << ' ' << symbols << ' ' << patches.size() * (32*32 + 2*16*16)
                  << ' ' << bench.cycles - start << '\n';
    }
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
