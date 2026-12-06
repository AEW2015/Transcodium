// Joined HEVC, 2x2 scaler and AV1 replay, adapted from the Agilex 5 simulation.
#include "Vuhd_transcode.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <vector>

constexpr unsigned width = 3840, height = 2160;
constexpr unsigned uhd_bytes = width * height * 3 / 2, hd_bytes = uhd_bytes / 4;
constexpr unsigned decoded_beat = 8, scaled_beat = 2;

static void require(bool passed, const char *reason) {
    if (!passed) throw std::runtime_error(reason);
}

static void tick(Vuhd_transcode &dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static void read_exact(std::istream &stream, std::vector<uint8_t> &bytes) {
    stream.read(reinterpret_cast<char *>(bytes.data()), bytes.size());
    require(stream.good(), "truncated input or reference picture");
}

static std::vector<uint8_t> box_scale(const std::vector<uint8_t> &full) {
    std::vector<uint8_t> result;
    result.reserve(hd_bytes);
    unsigned offset = 0;
    for (unsigned divisor : {1, 2, 2}) {
        const unsigned w = width / divisor, h = height / divisor;
        for (unsigned y = 0; y < h; y += 2) {
            const uint8_t *row = full.data() + offset + y * w;
            for (unsigned x = 0; x < w; x += 2)
                result.push_back((row[x] + row[x + 1] + row[w + x] + row[w + x + 1] + 2) / 4);
        }
        offset += w * h;
    }
    return result;
}

static void write_reconstruction(Vuhd_transcode &dut, std::ostream &output) {
    // The selected DC profile reconstructs one constant per 64x64 superblock per plane.
    constexpr unsigned cols = 30, rows = 17;
    std::array<std::array<char, cols * rows>, 3> palette;
    for (unsigned i = 0; i < cols * rows; ++i) {
        dut.recon_sb = i;
        dut.eval();
        palette[0][i] = static_cast<char>(dut.recon_y);
        palette[1][i] = static_cast<char>(dut.recon_u);
        palette[2][i] = static_cast<char>(dut.recon_v);
    }
    std::array<char, width / 2> line;
    for (unsigned plane = 0; plane < 3; ++plane) {
        const unsigned size = plane == 0 ? 64 : 32;
        for (unsigned y = 0; y < (plane == 0 ? 1080u : 540u); ++y) {
            for (unsigned x = 0; x < cols; ++x)
                std::fill_n(line.begin() + x * size, size, palette[plane][(y / size) * cols + x]);
            output.write(line.data(), cols * size);
        }
    }
}

int main(int argc, char **argv) try {
    require(argc == 7, "expected access-unit table, HEVC input, UHD reference, OBU, reconstruction and stall flag");
    std::ifstream jobs(argv[1]), hevc(argv[2], std::ios::binary), oracle(argv[3], std::ios::binary);
    std::ofstream obu(argv[4], std::ios::binary), reconstruction(argv[5], std::ios::binary);
    require(jobs && hevc && oracle && obu && reconstruction, "could not open a replay file");
    const bool stall = std::string(argv[6]) == "stall";
    std::mt19937 rng(81751);
    Vuhd_transcode dut;
    dut.clk = 0;
    dut.rst = 1;
    dut.s_valid = dut.s_last = dut.byte_ready = dut.done_ready = 0;
    dut.s_data = dut.external_ref_sample = dut.recon_sb = 0;
    dut.external_ref_valid = dut.external_write_ready = 0;
    dut.eval();
    tick(dut);
    dut.rst = 0;
    std::vector<uint64_t> reference(uhd_bytes / decoded_beat), candidate(reference.size());
    std::vector<uint8_t> full(uhd_bytes);
    unsigned frame = 0, length, expected_bytes, inter;
    while (jobs >> length >> expected_bytes >> inter) {
        std::vector<uint8_t> au(length);
        read_exact(hevc, au);
        read_exact(oracle, full);
        const auto scaled = box_scale(full);
        unsigned sent = 0, decoded = 0, reduced = 0, emitted = 0, ends = 0, reads = 0;
        bool offer = false, ref_offer = false, held_byte = false, held_write = false, held_done = false;
        uint32_t last_byte = 0, last_addr = 0;
        uint64_t last_data = 0;
        for (unsigned cycles = 1; ; ++cycles) {
            require(cycles <= 20'000'000, "picture watchdog expired");
            if (sent < length && (!stall || rng() % 8 != 0)) offer = true;
            if (!stall || rng() % 1024 != 0) ref_offer = true;
            dut.s_valid = offer;
            dut.s_data = offer ? au[sent] : 0;
            dut.s_last = sent + 1 == length;
            dut.byte_ready = !stall || rng() % 8 != 0;
            dut.done_ready = !stall || rng() % 5 == 0;
            dut.external_ref_valid = ref_offer;
            dut.external_write_ready = !stall || rng() % 1024 != 0;
            dut.eval();
            const unsigned addr = dut.decoded_addr;
            const unsigned ref_addr = dut.external_ref_addr;
            dut.external_ref_sample = ref_addr < uhd_bytes ? reference[ref_addr / decoded_beat] : 0;
            dut.eval();

            if (held_write)
                require(dut.external_write_valid && addr == last_addr && dut.decoded_pixels == last_data,
                        "surface write changed under backpressure");
            held_write = dut.external_write_valid && !dut.external_write_ready;
            last_addr = addr;
            last_data = dut.decoded_pixels;
            if (dut.s_valid && dut.s_ready) { ++sent; offer = false; }
            if (dut.external_ref_ready && dut.external_ref_valid) {
                require(dut.decoded_fire && ref_addr % decoded_beat == 0 && ref_addr <= uhd_bytes - decoded_beat,
                        "invalid zero-motion reference read");
                ++reads;
                ref_offer = false;
            }
            require(bool(dut.external_write_valid && dut.external_write_ready) == bool(dut.decoded_fire),
                    "surface write and decoder disagree");
            if (dut.decoded_fire) {
                require(addr == decoded && decoded + decoded_beat <= uhd_bytes, "out-of-order decoded beat");
                for (unsigned lane = 0; lane < decoded_beat; ++lane)
                    require(uint8_t(dut.decoded_pixels >> (8 * lane)) == full[decoded + lane],
                            "RTL HEVC samples differ from FFmpeg");
                candidate[addr / decoded_beat] = dut.decoded_pixels;
                decoded += decoded_beat;
            }
            if (dut.scaled_fire) {
                require(reduced + scaled_beat <= hd_bytes, "too many scaled samples");
                for (unsigned lane = 0; lane < scaled_beat; ++lane)
                    require(uint8_t(dut.scaled_pixel >> (8 * lane)) == scaled[reduced + lane],
                            "RTL scaler differs from rounded 2x2 box reference");
                reduced += scaled_beat;
            }
            const unsigned visible = dut.byte_data | (unsigned(dut.byte_last) << 8);
            if (held_byte) require(dut.byte_valid && visible == last_byte, "AV1 byte changed during stall");
            held_byte = dut.byte_valid && !dut.byte_ready;
            last_byte = visible;
            if (dut.byte_valid && dut.byte_ready) {
                require(!ends, "multiple output streams for one picture");
                obu.put(static_cast<char>(dut.byte_data));
                ++emitted;
                ends += dut.byte_last;
            }
            if (held_done) require(dut.done_valid && dut.status == 0, "completion changed during stall");
            held_done = dut.done_valid && !dut.done_ready;
            if (dut.done_valid && dut.done_ready) {
                require(dut.status == 0 && sent == length, "rejected or incomplete HEVC access unit");
                require(decoded == uhd_bytes && reduced == hd_bytes, "incomplete output surfaces");
                require(reads == (inter ? uhd_bytes / decoded_beat : 0), "unexpected reference read count");
                require(ends == 1 && emitted == expected_bytes, "AV1 picture length differs from board capture");
                write_reconstruction(dut, reconstruction);
                reference.swap(candidate);
                std::cout << "frame " << ++frame << " cycles " << cycles << " OBU bytes " << emitted << '\n';
                tick(dut);
                break;
            }
            tick(dut);
        }
    }
    require(frame && jobs.eof() && hevc.peek() == EOF && oracle.peek() == EOF, "incomplete replay");
    require(obu && reconstruction, "output write failed");
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
