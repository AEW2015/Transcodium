#include "Vnv12_coding_unit_reader.h"

#include <algorithm>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <optional>
#include <random>
#include <stdexcept>
#include <vector>

#ifndef READER_WIDTH
#define READER_WIDTH 1920
#define READER_HEIGHT 1080
#define READER_LUMA_PITCH 1952
#define READER_CHROMA_PITCH 1984
#define READER_PLANAR 0
#endif
constexpr unsigned Width = READER_WIDTH, Height = READER_HEIGHT;
constexpr unsigned LumaPitch = READER_LUMA_PITCH, ChromaPitch = READER_CHROMA_PITCH;
constexpr bool Planar = READER_PLANAR;
constexpr unsigned FrameBytes = Width * Height * 3 / 2;
constexpr unsigned LinesPerGroup = Planar ? 48 : 24;
constexpr unsigned GroupsPerBand = Width / (Planar ? 64 : 32), Bands = (Height + 15) / 16;
constexpr unsigned Samples = Width / 16 * Bands * 384;
constexpr unsigned ReadsPerFrame = LinesPerGroup * GroupsPerBand * Bands;
constexpr uint64_t LumaBase = 0x2000000, ChromaBase = 0x2400000;

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

void tick(Vnv12_coding_unit_reader& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void begin_frame(Vnv12_coding_unit_reader& dut, uint64_t chroma) {
    require(dut.cmd_ready, "reader still owns a surface");
    dut.luma_base = LumaBase;
    dut.chroma_base = chroma;
    dut.cmd_valid = 1;
    tick(dut);
    dut.cmd_valid = 0;
}

void take_status(Vnv12_coding_unit_reader& dut, unsigned status) {
    require(dut.done_valid && dut.done_status == status, "unexpected terminal status");
    dut.done_ready = 1;
    tick(dut);
    dut.done_ready = 0;
}

void fault_cases(Vnv12_coding_unit_reader& dut) {
    begin_frame(dut, LumaBase);
    require(!dut.arvalid && !dut.sample_valid, "invalid range started access");
    take_status(dut, 1);
    begin_frame(dut, ChromaBase);
    dut.arready = 1;
    tick(dut);
    dut.arready = 0;
    require(dut.rready, "read address did not accept");
    dut.rvalid = 1;
    dut.rresp = 0;
    dut.rlast = 0;
    tick(dut);
    require(dut.rready && !dut.arvalid && !dut.sample_valid && !dut.done_valid,
            "malformed reply failed to drain through RLAST");
    dut.rlast = 1;
    tick(dut);
    dut.rvalid = 0;
    take_status(dut, 2);
}

uint64_t expected_address(unsigned ordinal) {
    const unsigned group = ordinal / LinesPerGroup;
    const unsigned row = ordinal % LinesPerGroup;
    const unsigned band = group / GroupsPerBand, column = group % GroupsPerBand;
    if (Planar) {
        if (row < 32)
            return LumaBase + std::min(band * 16 + row / 2, Height - 1) * LumaPitch + column * 64 + row % 2 * 32;
        return ChromaBase + (row >= 40 ? Height / 2 * ChromaPitch : 0) +
               std::min(band * 8 + row % 8, Height / 2 - 1) * ChromaPitch + column * 32;
    }
    if (row < 16)
        return LumaBase + std::min(band * 16 + row, Height - 1) * LumaPitch + column * 32;
    return ChromaBase + std::min(band * 8 + row - 16, Height / 2 - 1) * ChromaPitch + column * 32;
}

uint8_t read_pixel(const std::vector<uint8_t>& frame, uint64_t address) {
    if (address < ChromaBase) {
        unsigned offset = unsigned(address - LumaBase);
        return frame[(offset / LumaPitch) * Width + offset % LumaPitch];
    }
    unsigned offset = unsigned(address - ChromaBase);
    unsigned row = offset / ChromaPitch, col = offset % ChromaPitch;
    if (Planar) {
        unsigned chroma_plane = row / (Height / 2);
        return frame[Width * Height + chroma_plane * Width * Height / 4 + row % (Height / 2) * Width / 2 + col];
    }
    unsigned plane = col & 1;
    return frame[Width * Height + plane * Width * Height / 4 + row * Width / 2 + col / 2];
}

void replay(Vnv12_coding_unit_reader& dut, const std::vector<uint8_t>& frame, std::ostream& capture,
            unsigned frame_index) {
    begin_frame(dut, ChromaBase);
    std::mt19937 random(0x18df + frame_index);
    std::optional<uint64_t> address, held_address;
    std::optional<unsigned> held_sample;
    unsigned latency = 0, reads = 0, samples = 0;
    uint64_t cycles = 0;
    while (!dut.done_valid && cycles++ < 3ULL * Samples) {
        dut.arready = random() % 5 != 0;
        dut.sample_ready = random() % 11 != 0;
        dut.rlast = 1;
        dut.rresp = 0;
        dut.rvalid = address && latency == 0;
        if (dut.rvalid) {
            for (unsigned word = 0; word < 8; ++word) {
                uint32_t value = 0;
                for (unsigned byte = 0; byte < 4; ++byte)
                    value |= uint32_t(read_pixel(frame, *address + 4 * word + byte)) << (8 * byte);
                dut.rdata[word] = value;
            }
        }
        dut.eval();
        if (held_address) require(dut.arvalid && dut.araddr == *held_address, "DDR address changed while stalled");
        if (dut.arvalid) {
            require(!address && reads < ReadsPerFrame && dut.araddr == expected_address(reads),
                    "incorrect AXI row, pitch, position or padding");
            if (dut.arready) {
                address = dut.araddr;
                held_address.reset();
                latency = random() % 8 + 1;
                ++reads;
            } else {
                held_address = dut.araddr;
            }
        }
        if (dut.rvalid && dut.rready) address.reset();
        if (latency) --latency;

        const unsigned beat = dut.sample_data | (unsigned(dut.sample_last) << 8);
        if (held_sample) require(dut.sample_valid && beat == *held_sample, "sample changed while stalled");
        if (dut.sample_valid && dut.sample_ready) {
            require(bool(dut.sample_last) == (samples == Samples - 1), "incorrect final coding-unit marker");
            capture.put(char(dut.sample_data));
            ++samples;
            held_sample.reset();
        } else if (dut.sample_valid) {
            held_sample = beat;
        }
        tick(dut);
    }
    require(!address && samples == Samples && reads == ReadsPerFrame && capture.good(),
            "incomplete frame or undrained read");
    take_status(dut, 0);
    std::cout << "picture=" << frame_index << " reads=" << reads << " output_bytes=" << samples
              << " cycles=" << cycles << '\n';
}

int main(int argc, const char** argv) try {
    require(argc == 3, "usage: Vnv12_coding_unit_reader source.i420 result.ctu");
    std::ifstream source(argv[1], std::ios::binary);
    std::ofstream capture(argv[2], std::ios::binary);
    require(source.good() && capture.good(), "could not open fixtures");
    Vnv12_coding_unit_reader dut;
    dut.cmd_valid = dut.arready = dut.rvalid = dut.rlast = dut.done_ready = dut.sample_ready = 0;
    dut.reset = 1;
    tick(dut);
    dut.reset = 0;
    dut.eval();
    fault_cases(dut);
    std::vector<uint8_t> frame(FrameBytes);
    unsigned sequence = 0;
    while (source.read(reinterpret_cast<char*>(frame.data()), frame.size())) replay(dut, frame, capture, sequence++);
    require(sequence && source.eof() && !source.gcount(), "empty or partial source frame");
    dut.final();
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
