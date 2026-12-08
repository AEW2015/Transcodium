#ifdef AV1_ENTROPY
#include "Vav1_dc_entropy_block.h"
#include "../entropy/av1_coeff_events_ref.h"
using Model = Vav1_dc_entropy_block;
#elif defined(AV1_SCANNED)
#include "Vav1_dc_scanned_block.h"
using Model = Vav1_dc_scanned_block;
#elif defined(DC_CLOSED_LOOP)
#include "Vav1_dc_transform_reconstruct.h"
using Model = Vav1_dc_transform_reconstruct;
#else
#include "Vav1_transform_reconstruct.h"
using Model = Vav1_transform_reconstruct;
#endif

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <vector>

#if defined(AV1_ENTROPY) && defined(AV1_EVENT_CAPTURE)
#include "../entropy/rate/capture_trace.h"
#endif

extern "C" {
void av1_fwd_txfm2d_16x16_c(const int16_t*, int32_t*, int, uint8_t, int);
void av1_fwd_txfm2d_32x32_c(const int16_t*, int32_t*, int, uint8_t, int);
void av1_inv_txfm2d_add_16x16_c(const int32_t*, uint16_t*, int, uint8_t, int);
void av1_inv_txfm2d_add_32x32_c(const int32_t*, uint16_t*, int, uint8_t, int);
int16_t av1_dc_quant_QTX(int qindex, int delta, int bit_depth);
int16_t av1_ac_quant_QTX(int qindex, int delta, int bit_depth);
#ifdef AV1_SCANNED
struct AomScanOrder { const int16_t* scan; const int16_t* inverse; };
extern const AomScanOrder av1_scan_orders[][16];
#endif
#ifdef DC_CLOSED_LOOP
void aom_dc_128_predictor_16x16_c(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);
void aom_dc_left_predictor_16x16_c(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);
void aom_dc_top_predictor_16x16_c(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);
void aom_dc_predictor_16x16_c(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);
void aom_dc_128_predictor_32x32_c(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);
void aom_dc_left_predictor_32x32_c(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);
void aom_dc_top_predictor_32x32_c(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);
void aom_dc_predictor_32x32_c(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);
#endif
}

static constexpr unsigned size = FDCT_SIZE;
static constexpr unsigned block_samples = size * size;
static constexpr unsigned width = 1920, height = 1080, luma_samples = width * height;
using ByteBlock = std::array<uint8_t, block_samples>;
using ReconBlock = std::array<uint16_t, block_samples>;
struct VerifiedBlock {
    ReconBlock reconstructed, reference;
};

struct ReplayCounts {
    uint64_t nonzero = 0;
#if defined(AV1_SCANNED) || defined(AV1_ENTROPY)
    uint64_t blocks = 0, units = 0, cycles = 0, maximum_block_cycles = 0;
#endif
#if defined(AV1_ENTROPY) && defined(AV1_EVENT_CAPTURE)
    Av1RateCapture* capture = nullptr;
#endif
};

#ifdef AV1_ENTROPY
using Event = std::array<int, 5>;

static void collect_event(void* opaque, int kind, int context, int value, int alphabet, int chroma) {
    static_cast<std::vector<Event>*>(opaque)->push_back({kind, context, value, alphabet, chroma});
}
#endif

static void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

static void tick(Model& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static VerifiedBlock project(Model& dut, const ByteBlock& samples, unsigned qindex,
                             unsigned keep, uint8_t dc, std::mt19937& rng, ReplayCounts& counts) {
    std::array<int16_t, block_samples> residual;
    std::array<int32_t, block_samples> reference;
    for (unsigned i = 0; i < block_samples; ++i) residual[i] = int(samples[i]) - dc;
    if constexpr (size == 32) av1_fwd_txfm2d_32x32_c(residual.data(), reference.data(), size, 0, 8);
    else av1_fwd_txfm2d_16x16_c(residual.data(), reference.data(), size, 0, 8);

    const int dc_step = av1_dc_quant_QTX(qindex, 0, 8), ac_step = av1_ac_quant_QTX(qindex, 0, 8);
    constexpr int scale = size == 32 ? 1 : 0;
    unsigned expected_nonzero = 0, actual_nonzero = 0;
#if defined(AV1_SCANNED) || defined(AV1_ENTROPY)
    std::array<int32_t, block_samples> levels;
#endif
#ifdef AV1_SCANNED
    // libaom 3.8.2 uses TX_16X16=2, TX_32X32=3 and DCT_DCT=0.
    const int16_t* order = av1_scan_orders[size == 32 ? 3 : 2][0].scan;
#endif
    for (unsigned x = 0; x < size; ++x) {
        for (unsigned y = 0; y < size; ++y) {
            const unsigned index = x * size + y;
            const int step = index == 0 ? dc_step : ac_step;
            const int coefficient = x < keep && y < keep ? reference[index] : 0;
            const int multiplier = coefficient < 0 ? -1 : 1;
            const int level = ((std::abs(coefficient) << scale) + step / 2) / step;
#if defined(AV1_SCANNED) || defined(AV1_ENTROPY)
            levels[index] = multiplier * level;
#endif
            reference[index] = multiplier * ((level * step) >> scale);
            expected_nonzero += level != 0;
        }
    }
    ReconBlock expected, reconstructed;
    expected.fill(dc);
    if constexpr (size == 32) av1_inv_txfm2d_add_32x32_c(reference.data(), expected.data(), size, 0, 8);
    else av1_inv_txfm2d_add_16x16_c(reference.data(), expected.data(), size, 0, 8);

    bool input_pending = false;
    unsigned sent = 0, delivered = 0;
#ifdef AV1_SCANNED
    unsigned eob = block_samples;
    while (eob && levels[order[eob - 1]] == 0) --eob;
    unsigned next = eob;
    bool header_seen = false;
#endif
#ifdef AV1_ENTROPY
    std::vector<Event> events;
    const unsigned context = counts.blocks % 3;
    const int block_eob = av1_reference_coeff_events(size, levels.data(), size == 16, context, collect_event, &events);
    require(block_eob >= 0, "libaom rejected the camera coefficient block");
    events.insert(events.begin(), {7, int(counts.blocks % 13), block_eob == 0, 2, size == 16});
    size_t event = 0;
    bool entropy_done = false;
#endif
    unsigned cycle = 0;
    for (; cycle < 32768; ++cycle) {
        if (delivered == block_samples
#ifdef AV1_SCANNED
            && header_seen && next == 0
#endif
#ifdef AV1_ENTROPY
            && entropy_done
#endif
            ) break;
        if (sent < block_samples && rng() % 9 != 0) input_pending = true;
        dut.pixel_valid = input_pending;
        dut.recon_ready = rng() % 7 != 0;
#ifdef AV1_SCANNED
        dut.block_ready = rng() % 5 == 0;
        dut.coeff_ready = rng() % 4 != 0;
#endif
#ifdef AV1_ENTROPY
        dut.symbol_ready = rng() % 4 != 0;
        dut.done_ready = rng() % 5 == 0;
#endif
#ifndef DC_CLOSED_LOOP
        dut.prediction_valid = 1;
        dut.prediction = uint32_t(dc) * 0x01010101;
        dut.predictors = dut.prediction;
#endif
        // Change configuration after beat zero to verify block-local latching.
        dut.dc_qindex = sent == 0 ? qindex : 254;
        dut.ac_qindex = dut.dc_qindex;
        dut.frequency_count = sent == 0 ? keep : 0;
        dut.samples = 0;
        if (input_pending) {
            for (unsigned lane = 0; lane < 4; ++lane) dut.samples |= uint32_t(samples[sent + lane]) << (8 * lane);
        }
        dut.eval();
#ifdef AV1_ENTROPY
        if (dut.symbol_valid) {
            const Event observed{dut.symbol_kind, dut.symbol_context, dut.symbol_value, dut.symbol_alphabet,
                                 dut.symbol_chroma};
            if (event < events.size() && observed != events[event]) {
                const Event& expected = events[event];
                std::cerr << "block " << counts.blocks << " event " << event << " got " << observed[0] << '/'
                          << observed[1] << '/' << observed[2] << " expected " << expected[0] << '/'
                          << expected[1] << '/' << expected[2] << '\n';
            }
            require(!entropy_done && event < events.size() && observed == events[event],
                    "joined RTL coefficient event differs from libaom's encoder");
            if (dut.symbol_ready) {
#ifdef AV1_EVENT_CAPTURE
                counts.capture->accepted(dut.symbol_kind, dut.symbol_context, dut.symbol_value, dut.symbol_alphabet);
#endif
                ++event;
            }
        }
        if (dut.done_valid) {
            require(!entropy_done && !dut.done_error && event == events.size(),
                    "joined RTL entropy completion failed or arrived before its events");
            entropy_done = dut.done_ready;
        }
#endif
#ifdef AV1_SCANNED
        if (dut.block_valid) {
            if (header_seen || dut.block_error || dut.block_eob != eob)
                std::cerr << "size=" << size << " block=" << counts.blocks << " cycle=" << cycle
                          << " old_header=" << header_seen << " error=" << unsigned(dut.block_error)
                          << " eob=" << dut.block_eob << " expected_eob=" << eob
                          << " levels=" << actual_nonzero << " expected_levels=" << expected_nonzero << '\n';
            require(!header_seen && !dut.block_error && dut.block_eob == eob, "RTL scan EOB differs from libaom");
            header_seen = dut.block_ready;
        }
        if (dut.coeff_valid) {
            require(header_seen && next > 0, "RTL scan emitted a coefficient outside its block");
            const unsigned addr = order[next - 1];
            const unsigned bits = dut.coeff_level;
            const int level = int(bits) - ((bits & 0x100000) ? 0x200000 : 0);
            require(dut.coeff_index == next - 1 && dut.coeff_last == (next == 1) &&
                    dut.coeff_x == addr / size && dut.coeff_y == addr % size && level == levels[addr],
                    "RTL coefficient scan differs from libaom coefficients or scan arrays");
            if (dut.coeff_ready) --next;
        }
#endif
        for (unsigned lane = 0; lane < 4; ++lane) actual_nonzero += (dut.accepted_nonzero >> lane) & 1;
        if (dut.pixel_ready && dut.pixel_valid) {
            sent += 4;
            input_pending = false;
        }
        if (dut.recon_valid && dut.recon_ready) {
            const unsigned x = delivered % size, y = delivered / size;
            require(dut.recon_x == x && dut.recon_y == y, "reconstructed coordinate differs");
            require(dut.recon_last == (delivered + 4 == block_samples), "reconstructed block boundary differs");
            for (unsigned lane = 0; lane < 4; ++lane) {
                reconstructed[delivered + lane] = (dut.recon_pixels >> (8 * lane)) & 255;
                require(reconstructed[delivered + lane] == expected[delivered + lane],
                        "joined RTL transform/reconstruction differs from independent software reference");
            }
            delivered += 4;
        }
        tick(dut);
    }
    require(sent == block_samples && delivered == block_samples, "reconstruction input block timed out");
    require(actual_nonzero == expected_nonzero, "RTL quantizer sparsity differs from libaom-based reference");
    counts.nonzero += actual_nonzero;
#ifdef AV1_SCANNED
    require(header_seen && next == 0, "coefficient scan timed out");
    counts.units += eob;
#endif
#ifdef AV1_ENTROPY
    require(entropy_done, "coefficient entropy timed out");
    counts.units += events.size();
#endif
#if defined(AV1_SCANNED) || defined(AV1_ENTROPY)
    ++counts.blocks;
    counts.cycles += cycle;
    counts.maximum_block_cycles = std::max(counts.maximum_block_cycles, uint64_t(cycle));
#endif

    return {reconstructed, expected};
}

#ifdef DC_CLOSED_LOOP
using Edge = std::array<uint8_t, size>;
using DcPredictor = void (*)(uint8_t*, std::ptrdiff_t, const uint8_t*, const uint8_t*);

static uint8_t reference_dc(const Edge& top, const Edge& left, bool have_top, bool have_left) {
    constexpr std::array<DcPredictor, 4> dc16{
        aom_dc_128_predictor_16x16_c, aom_dc_left_predictor_16x16_c,
        aom_dc_top_predictor_16x16_c, aom_dc_predictor_16x16_c};
    constexpr std::array<DcPredictor, 4> dc32{
        aom_dc_128_predictor_32x32_c, aom_dc_left_predictor_32x32_c,
        aom_dc_top_predictor_32x32_c, aom_dc_predictor_32x32_c};
    ByteBlock reference;
    const auto& predictors = size == 16 ? dc16 : dc32;
    predictors[2 * have_top + have_left](reference.data(), size, top.data(), left.data());
    return reference[0];
}

static void begin_block(Model& dut, const Edge& top, const Edge& left, bool top_available,
                        bool left_available, bool tile_left, uint8_t expected_dc, const ReplayCounts& counts) {
#ifdef AV1_ENTROPY
    dut.chroma = size == 16;
    dut.dc_sign_context = counts.blocks % 3;
    dut.txb_skip_context = counts.blocks % 13;
#else
    (void)counts;
#endif
    for (unsigned word = 0; word < size / 4; ++word) {
        dut.top_border[word] = 0;
        dut.left_border[word] = 0;
        for (unsigned lane = 0; lane < 4; ++lane) {
            dut.top_border[word] |= uint32_t(top[word * 4 + lane]) << (8 * lane);
            dut.left_border[word] |= uint32_t(left[word * 4 + lane]) << (8 * lane);
        }
    }
    dut.top_available = top_available;
    dut.left_available = left_available;
    dut.tile_top = !top_available;
    dut.tile_left = tile_left;
    dut.pixel_valid = 0;
    dut.border_valid = 1;
    dut.eval();
    require(dut.border_ready, "next tile-local border was not accepted after block retirement");
    tick(dut);
    dut.border_valid = 0;
#ifdef AV1_ENTROPY
    dut.chroma = size != 16;
    dut.dc_sign_context = 3;
    dut.txb_skip_context = 15;
#endif
    for (unsigned cycle = 0; !dut.block_active && cycle < 8; ++cycle) tick(dut);
    require(dut.block_active && dut.prediction_dc == expected_dc, "tile-local RTL DC value differs from libaom");
}
#endif

int main(int argc, char** argv) try {
    require(argc == 6 || argc == 7, "usage: model camera.nv12 plane-output.yuv frames qindex keep [first-frame]");
    std::ifstream input(argv[1], std::ios::binary);
    std::ofstream output(argv[2], std::ios::binary);
    const unsigned frames = std::stoul(argv[3]), qindex = std::stoul(argv[4]), keep = std::stoul(argv[5]);
    const unsigned first = argc == 7 ? std::stoul(argv[6]) : 0;
    require(input && output && frames > 0 && qindex > 0 && qindex <= 255 && keep > 0 && keep <= size, "invalid probe");
    input.seekg(std::streamoff(first) * (luma_samples * 3 / 2));
    require(bool(input), "cannot seek to the probe's first frame");
    Model dut;
#if !defined(AV1_SCANNED) && !defined(AV1_ENTROPY)
    dut.quantized_ready = 0;
#endif
    dut.rst = 1;
    dut.clk = 0;
    dut.eval();
    tick(dut);
    dut.rst = 0;

    const unsigned plane_width = size == 32 ? width : width / 2;
    const unsigned plane_height = size == 32 ? height : height / 2;
    const unsigned planes = size == 32 ? 1 : 2;
    std::vector<uint8_t> picture(luma_samples * 3 / 2), decoded(plane_width * plane_height);
#ifdef DC_CLOSED_LOOP
    std::vector<uint8_t> reference(plane_width * plane_height);
    const unsigned block_columns = plane_width / size;
    const unsigned block_rows = (plane_height + size - 1) / size;
    std::vector<bool> committed(block_columns * block_rows);
    uint64_t predictions = 0, tile_left_masks = 0, extended_left = 0;
#endif
    std::mt19937 rng(393492);
    ReplayCounts counts;
#if defined(AV1_ENTROPY) && defined(AV1_EVENT_CAPTURE)
    Av1RateCapture capture(std::string(argv[2]) + ".events");
    counts.capture = &capture;
#endif
    ByteBlock block;
    for (unsigned frame = 0; frame < frames; ++frame) {
        input.read(reinterpret_cast<char*>(picture.data()), picture.size());
        require(size_t(input.gcount()) == picture.size(), "input frame ended early");
        for (unsigned plane = 0; plane < planes; ++plane) {
            const auto process_block = [&](unsigned top, unsigned left, uint8_t dc) {
                    for (unsigned y = 0; y < size; ++y) {
                        const unsigned row = std::min(top + y, plane_height - 1);
                        for (unsigned x = 0; x < size; ++x) {
                            const unsigned column = left + x;
                            const unsigned offset = size == 32 ? row * width + column :
                                                    luma_samples + row * width + 2 * column + plane;
                            block[y * size + x] = picture[offset];
                        }
                    }
                    const auto checked = project(dut, block, qindex, keep, dc, rng, counts);
#if defined(AV1_ENTROPY) && defined(AV1_EVENT_CAPTURE)
                    capture.block(first + frame, size == 32 ? 0 : plane + 1, top, left);
#endif
                    for (unsigned y = 0; y < size && top + y < plane_height; ++y) {
                        for (unsigned x = 0; x < size; ++x) {
                            const unsigned destination = (top + y) * plane_width + left + x;
                            decoded[destination] = checked.reconstructed[y * size + x];
#ifdef DC_CLOSED_LOOP
                            reference[destination] = checked.reference[y * size + x];
#endif
                        }
                    }
            };
#ifdef DC_CLOSED_LOOP
            std::fill(decoded.begin(), decoded.end(), 0xa5);
            std::fill(reference.begin(), reference.end(), 0x5a);
            std::fill(committed.begin(), committed.end(), false);
            const unsigned tile_width = plane_width / 2;
            for (unsigned tile = 0; tile < plane_width; tile += tile_width) {
                for (unsigned sb_y = 0; sb_y < plane_height; sb_y += size * 2) {
                    for (unsigned sb_x = tile; sb_x < tile + tile_width; sb_x += size * 2) {
                        for (unsigned quadrant = 0; quadrant < 4; ++quadrant) {
                            const unsigned top = sb_y + (quadrant / 2) * size;
                            const unsigned left = sb_x + (quadrant % 2) * size;
                            const unsigned index = (top / size) * block_columns + left / size;
                            const bool have_top = top > 0, have_left = left > tile;
                            require(top < plane_height && !committed[index] &&
                                        (!have_top || committed[index - block_columns]) &&
                                        (!have_left || committed[index - 1]),
                                    "tile order used a non-causal reconstructed neighbor");
                            Edge rtl_above{}, rtl_left{}, ref_above{}, ref_left{};
                            for (unsigned i = 0; i < size; ++i) {
                                if (have_top) {
                                    const unsigned edge = (top - 1) * plane_width + left + i;
                                    rtl_above[i] = decoded[edge];
                                    ref_above[i] = reference[edge];
                                }
                                if (left > 0) {
                                    const unsigned edge = std::min(top + i, plane_height - 1) * plane_width + left - 1;
                                    rtl_left[i] = decoded[edge];  // Includes stale cross-tile data, masked in RTL.
                                    ref_left[i] = reference[edge];
                                }
                            }
                            const uint8_t dc = reference_dc(ref_above, ref_left, have_top, have_left);
                            begin_block(dut, rtl_above, rtl_left, have_top, left > 0, !have_left, dc, counts);
                            process_block(top, left, dc);
                            committed[index] = true;
                            ++predictions;
                            tile_left_masks += left > 0 && !have_left;
                            extended_left += have_left && top + size > plane_height;
                        }
                    }
                }
            }
            require(std::all_of(committed.begin(), committed.end(), [](bool done) { return done; }),
                    "tile schedule omitted a transform block");
#else
            for (unsigned top = 0; top < plane_height; top += size)
                for (unsigned left = 0; left < plane_width; left += size)
                    process_block(top, left, 128);
#endif
            output.write(reinterpret_cast<char*>(decoded.data()), decoded.size());
        }
        std::cout << "probe_size=" << size << " completed_frame=" << first + frame + 1 << std::endl;
    }
    require(bool(output), "failed to write diagnostic reconstruction");
#if defined(AV1_ENTROPY) && defined(AV1_EVENT_CAPTURE)
    capture.close();
#endif
    std::cout << "probe_size=" << size << " first_frame=" << first << " frames=" << frames << " qindex=" << qindex
              << " retained=" << keep << " nonzero_coefficients=" << counts.nonzero << '\n';
#ifdef AV1_SCANNED
    std::cout << "scan_size=" << size << " scanned_blocks=" << counts.blocks << " scan_levels=" << counts.units
              << " cycles=" << counts.cycles << " max_block_cycles=" << counts.maximum_block_cycles << '\n';
#endif
#ifdef AV1_ENTROPY
    std::cout << "entropy_size=" << size << " entropy_blocks=" << counts.blocks << " coefficient_events=" << counts.units
              << " cycles=" << counts.cycles << " max_block_cycles=" << counts.maximum_block_cycles << '\n';
#endif
#ifdef DC_CLOSED_LOOP
    std::cout << "closed_loop_size=" << size << " predictions=" << predictions
              << " cross_tile_left_masks=" << tile_left_masks << " extended_bottom_left=" << extended_left << '\n';
#endif
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
