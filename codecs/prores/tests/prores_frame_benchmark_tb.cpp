#include "Vprores_frame_decode.h"

#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <vector>

constexpr unsigned width = 3840, height = 2160;
constexpr size_t luma_samples = width * height;
constexpr size_t frame_samples = 2 * luma_samples;

static void require(bool condition, const char* error) {
    if (!condition) throw std::runtime_error(error);
}

static void tick(Vprores_frame_decode& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static void replay(Vprores_frame_decode& dut, const char* input, std::ofstream& output,
                   unsigned latency, bool stalls, unsigned picture) {
    std::ifstream source(input, std::ios::binary);
    require(source.good(), "could not open ProRes packet");
    const std::vector<uint8_t> packet{std::istreambuf_iterator<char>(source), {}};
    require(!packet.empty() && packet.size() <= 0xffffff, "ProRes packet size is outside the descriptor range");
    std::vector<uint8_t> raster(frame_samples * 2);
    std::vector<bool> covered(frame_samples);
    dut.frame_bytes = packet.size();
    dut.start_valid = 1;
    dut.done_ready = 1;
    dut.eval();
    require(dut.start_ready, "previous ProRes picture did not retire");
    tick(dut);
    dut.start_valid = 0;

    bool pending = false, done = false, held = false;
    unsigned held_x = 0, held_y = 0, held_plane = 0;
    std::array<uint32_t, 3> held_word{};
    uint64_t cycles = 1, due = 0, response = 0, requests = 0, bytes_read = 0;
    uint64_t pixels = 0, first_pixels = 0, output_wait = 0, memory_wait = 0;
    while (!done) {
        dut.mem_req_ready = !pending && (!stalls || cycles % 11 != 5);
        dut.mem_rsp_valid = pending && cycles >= due;
        dut.mem_rsp_error = 0;
        dut.mem_rsp_data = response;
        dut.pixel_ready = !stalls || cycles % 13 > 2;
        dut.eval();

        if (held)
            require(dut.pixel_valid && dut.pixel_x == held_x && dut.pixel_y == held_y &&
                    dut.pixel_plane == held_plane && dut.pixels[0] == held_word[0] &&
                    dut.pixels[1] == held_word[1] && dut.pixels[2] == held_word[2],
                    "held ProRes pixels changed under backpressure");
        held = dut.pixel_valid && !dut.pixel_ready;
        held_x = dut.pixel_x;
        held_y = dut.pixel_y;
        held_plane = dut.pixel_plane;
        held_word = {dut.pixels[0], dut.pixels[1], dut.pixels[2]};
        output_wait += held;
        memory_wait += pending && !dut.mem_rsp_valid;

        if (dut.mem_req_valid && dut.mem_req_ready) {
            const unsigned offset = dut.mem_req_offset, size = dut.mem_req_bytes;
            require(!pending && size && size <= 8 && offset + size <= packet.size(),
                    "invalid ProRes read transaction");
            response = 0;
            for (unsigned i = 0; i < size; ++i)
                response |= uint64_t(packet[offset + i]) << (8 * i);
            ++requests;
            bytes_read += size;
            pending = true;
            due = cycles + latency;
        }
        if (dut.mem_rsp_valid && dut.mem_rsp_ready) pending = false;

        if (dut.pixel_valid && dut.pixel_ready) {
            const unsigned plane = dut.pixel_plane, x = dut.pixel_x, y = dut.pixel_y;
            const unsigned stride = plane ? width / 2 : width;
            require(plane < 3 && x < stride && y + 7 < height, "decoded ProRes coordinate is outside the visible image");
            const size_t plane_start = plane ? luma_samples + (plane - 1) * luma_samples / 2 : 0;
            const uint64_t lower = dut.pixels[0] | (uint64_t(dut.pixels[1]) << 32);
            for (unsigned i = 0; i < 8; ++i) {
                const unsigned shift = 10 * i;
                unsigned value;
                if (shift >= 64) value = dut.pixels[2] >> (shift - 64);
                else if (shift > 54) value = (lower >> shift) | (dut.pixels[2] << (64 - shift));
                else value = lower >> shift;
                value &= 1023;
                const size_t index = plane_start + (y + i) * stride + x;
                require(!covered[index], "ProRes core emitted a duplicate sample");
                covered[index] = true;
                raster[2 * index] = value;
                raster[2 * index + 1] = value >> 8;
            }
            pixels += 8;
            if (!first_pixels) first_pixels = cycles;
        }
        if (dut.done_valid) {
            if (dut.done_status)
                throw std::runtime_error("ProRes rejected picture with status " + std::to_string(dut.done_status));
            done = true;
        }
        tick(dut);
        require(++cycles < 100000000, "ProRes frame timed out");
    }
    require(pixels == frame_samples && !pending, "ProRes ended before the raster or request retired");
    output.write(reinterpret_cast<const char*>(raster.data()), raster.size());
    require(output.good(), "could not write decoded ProRes raster");
    std::cout << picture << ',' << cycles << ',' << packet.size() << ',' << requests << ',' << bytes_read << ','
              << pixels << ',' << first_pixels << ',' << output_wait << ',' << memory_wait << '\n';
}

int main(int argc, char** argv) {
    if (argc < 5) return 2;
    try {
        const unsigned latency = std::stoul(argv[1]);
        const bool stalls = std::stoi(argv[2]);
        require(latency > 0, "use a positive memory response latency");
        std::ofstream output(argv[3], std::ios::binary);
        require(output.good(), "could not open ProRes raster output");
        Vprores_frame_decode dut;
        dut.rst = 1;
        tick(dut);
        dut.rst = 0;
        std::cout << "picture,cycles,encoded_bytes,read_requests,requested_bytes,decoded_samples,"
                     "first_pixels_cycle,pixel_stall_cycles,memory_wait_cycles\n";
        for (int index = 4; index < argc; ++index)
            replay(dut, argv[index], output, latency, stalls, index - 4);
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
