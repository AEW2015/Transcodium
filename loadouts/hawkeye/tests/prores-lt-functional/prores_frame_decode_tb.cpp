#if defined(PRORES_HD_TEST)
#define PRORES_NV12_TEST 1
#include "Vprores_frame_half_nv12.h"
using Decoder = Vprores_frame_half_nv12;
#elif defined(PRORES_NV12_TEST)
#include "Vprores_frame_nv12.h"
using Decoder = Vprores_frame_nv12;
#else
#include "Vprores_frame_decode.h"
using Decoder = Vprores_frame_decode;
#endif

#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <optional>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

#ifdef PRORES_HD_TEST
constexpr unsigned WIDTH = 1920, HEIGHT = 1080, LUMA_BEAT = 4;
#else
constexpr unsigned WIDTH = 3840, HEIGHT = 2160, LUMA_BEAT = 8;
#endif
#ifdef PRORES_NV12_TEST
constexpr unsigned SAMPLES = 3 * WIDTH * HEIGHT / 2, SAMPLE_BYTES = 1;
#else
constexpr unsigned SAMPLES = 2 * WIDTH * HEIGHT, SAMPLE_BYTES = 2;
#endif

struct Output {
    unsigned count;
    std::array<unsigned, 8> addresses, values;
    bool operator==(const Output& other) const {
        return count == other.count && addresses == other.addresses && values == other.values;
    }
};

static void require(bool value, const char* description) {
    if (!value) throw std::runtime_error(description);
}

static void tick(Decoder& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static bool out_valid(const Decoder& dut) {
#ifdef PRORES_NV12_TEST
    return dut.write_valid;
#else
    return dut.pixel_valid;
#endif
}

static void set_out_ready(Decoder& dut, bool ready) {
#ifdef PRORES_NV12_TEST
    dut.write_ready = ready;
#else
    dut.pixel_ready = ready;
#endif
}

static void reset(Decoder& dut) {
    dut.rst = 1;
    dut.start_valid = 0;
    dut.mem_req_ready = 0;
    dut.mem_rsp_valid = 0;
    dut.mem_rsp_error = 0;
    set_out_ready(dut, false);
    dut.done_ready = 0;
    tick(dut);
    dut.rst = 0;
    dut.eval();
    require(dut.start_ready && !dut.mem_rsp_ready && !out_valid(dut) && !dut.done_valid,
            "reset leaked frame state");
}

static void submit(Decoder& dut, unsigned bytes) {
    require(dut.start_ready, "frame parser did not return to idle");
    dut.frame_bytes = bytes;
    dut.start_valid = 1;
    tick(dut);
    dut.start_valid = 0;
}

static Output get_pixels(const Decoder& dut) {
    Output result{};
#ifdef PRORES_NV12_TEST
    result.count = dut.write_count;
    require(result.count == LUMA_BEAT / 2 || result.count == LUMA_BEAT, "invalid NV12 output beat length");
    for (unsigned i = 0; i < result.count; ++i) {
        result.addresses[i] = dut.write_offset + i * WIDTH;
        result.values[i] = (dut.write_data >> (8*i)) & 255;
        require(result.addresses[i] < SAMPLES, "NV12 output outside destination");
    }
#else
    const unsigned plane = dut.pixel_plane;
    const unsigned width = plane == 0 ? WIDTH : WIDTH / 2;
    require(plane <= 2 && dut.pixel_x < width && dut.pixel_y + 7 < HEIGHT, "pixel outside UHD surface");
    const unsigned base = plane == 0 ? 0 : WIDTH * HEIGHT + (plane - 1) * WIDTH / 2 * HEIGHT;
    result.count = 8;
    for (unsigned y = 0; y < 8; ++y) {
        const unsigned word = 10 * y / 32;
        const unsigned shift = 10 * y % 32;
        uint64_t pair = dut.pixels[word];
        if (word < 2) pair |= uint64_t(dut.pixels[word + 1]) << 32;
        result.addresses[y] = base + (dut.pixel_y + y) * width + dut.pixel_x;
        result.values[y] = (pair >> shift) & 1023;
    }
#endif
    return result;
}

struct Response {
    uint64_t word;
    unsigned delay;
    bool fault;
};

static void replay(Decoder& dut, const std::string& name, const std::vector<uint8_t>& packet,
                   const std::vector<uint8_t>& reference, unsigned status,
                   unsigned expected_pixels, int fault_offset, bool stalled, std::ostream* capture) {
    std::vector<bool> seen(expected_pixels != 0 ? SAMPLES : 0);
    std::vector<uint8_t> scratch(capture ? SAMPLES : 0, 0xA5);
    std::optional<Response> response;
    std::optional<Output> held;
    std::optional<std::array<unsigned, 2>> held_request;
    unsigned reads = 0, bytes_read = 0, outputs = 0, wait_done = 0;
    unsigned req_wait = 0, rsp_wait = 0, pixel_stalls = 0;
    std::mt19937 rng(3708);
    submit(dut, packet.size());
    for (unsigned cycle = 1; cycle <= 12000000; ++cycle) {
        dut.mem_req_ready = !stalled || rng() % 8 != 0;
        dut.mem_rsp_valid = response && response->delay == 0;
        dut.mem_rsp_error = dut.mem_rsp_valid && response->fault;
        if (dut.mem_rsp_valid) dut.mem_rsp_data = response->word;
        const bool ready = !stalled || rng() % 11 != 0;
        set_out_ready(dut, ready);
        dut.done_ready = !stalled || wait_done >= 3;
        dut.eval();

        if (held) require(out_valid(dut) && *held == get_pixels(dut), "pixel changed under backpressure");
        if (out_valid(dut)) {
            const auto sample = get_pixels(dut);
            if (ready) {
                require(expected_pixels != 0, "unexpected provisional pixel in an early-abort test");
                for (unsigned index = 0; index < sample.count; ++index) {
                    const unsigned address = sample.addresses[index];
                    require(!seen[address], "duplicate output sample");
                    seen[address] = true;
                    unsigned expected = reference[SAMPLE_BYTES * address];
                    if (SAMPLE_BYTES == 2) expected |= unsigned(reference[2*address+1]) << 8;
                    if (expected != sample.values[index]) {
                        std::cerr << name << " address " << address << " got " << sample.values[index]
                                  << " expected " << expected << '\n';
                        throw std::runtime_error("native pixel differs from pinned FFmpeg");
                    }
                    if (capture) scratch[address] = sample.values[index];
                    ++outputs;
                }
                held.reset();
            } else {
                held = sample;
                ++pixel_stalls;
            }
        }
        if (dut.done_valid) {
            if (dut.done_status != status) {
                std::cerr << name << " received status " << unsigned(dut.done_status) << " expected " << status << '\n';
                throw std::runtime_error("wrong frame completion status");
            }
            require(!response && !dut.mem_req_valid, "completion before the memory reader drained");
            require(outputs == expected_pixels, "wrong number of output pixels");
            ++wait_done;
            if (dut.done_ready) {
                // A failed frame may have written provisional bytes. Publish
                // the scratch surface only after the successful frame fence.
                if (capture && status == 0) {
                    capture->write(reinterpret_cast<const char*>(scratch.data()), scratch.size());
                    require(capture->good(), "failed to publish committed NV12 frame");
                }
                tick(dut);
                std::cout << stalled << ' ' << name << ' ' << status << ' ' << outputs << ' ' << cycle << ' '
                          << reads << ' ' << bytes_read << ' ' << req_wait << ' ' << rsp_wait << ' '
                          << pixel_stalls << '\n';
                return;
            }
        }
        if (dut.mem_rsp_valid && dut.mem_rsp_ready) response.reset();
        if (response && response->delay) {
            --response->delay;
            ++rsp_wait;
        }

        const std::array<unsigned, 2> request{dut.mem_req_offset, dut.mem_req_bytes};
        if (held_request) require(dut.mem_req_valid && *held_request == request, "memory request changed under stall");
        if (dut.mem_req_valid) {
            if (!dut.mem_req_ready) {
                held_request = request;
                ++req_wait;
            } else {
                held_request.reset();
                const auto offset = request[0], size = request[1];
                require(!response, "second outstanding memory request");
                require(size >= 1 && size <= 8 && offset <= packet.size() && size <= packet.size() - offset,
                        "out-of-packet memory read");
                Response issued{0xD4D4D4D4D4D4D4D4ULL, stalled ? unsigned(rng() % 3) : 0u,
                                int(offset) == fault_offset};
                for (unsigned byte = 0; byte < size; ++byte) {
                    issued.word &= ~(uint64_t(255) << (8*byte));
                    issued.word |= uint64_t(packet[offset+byte]) << (8*byte);
                }
                response = issued;
                ++reads;
                bytes_read += size;
            }
        }
        tick(dut);
    }
    throw std::runtime_error("frame deadline: " + name);
}

static std::vector<uint8_t> read(const std::string& path, unsigned at, unsigned size) {
    std::ifstream file(path, std::ios::binary);
    require(file.good(), "could not open frame fixture");
    file.seekg(at);
    std::vector<uint8_t> data(size);
    file.read(reinterpret_cast<char*>(data.data()), size);
    require(unsigned(file.gcount()) == size, "short read in frame fixture");
    return data;
}

int main(int argc, char** argv) try {
    require(argc == 2 || (argc == 3 && SAMPLE_BYTES == 1), "usage: Vprores_frame_decode cases.txt [capture.nv12]");
    std::ofstream committed;
    if (argc == 3) {
        committed.open(argv[2], std::ios::binary);
        require(committed.good(), "could not open capture");
    }
    Decoder dut;
    reset(dut);
    submit(dut, 100);
    dut.mem_req_ready = 1;
    for (unsigned i = 0; i < 3 && !dut.mem_rsp_ready; ++i) tick(dut);
    require(dut.mem_rsp_ready, "reset test did not reach pending frame memory read");
    reset(dut);
    for (bool stalled : {false, true}) {
        std::ifstream cases(argv[1]);
        require(cases.good(), "could not open frame case list");
        std::string name, packet_path, raw_path;
        unsigned packet_offset, packet_size, raw_offset, status, expected_pixels;
        int fault_offset;
        while (cases >> name >> packet_path >> packet_offset >> packet_size >> raw_path
                     >> raw_offset >> status >> expected_pixels >> fault_offset) {
            const auto packet = read(packet_path, packet_offset, packet_size);
            const auto raw = expected_pixels != 0 ?
                             read(raw_path, raw_offset, SAMPLES * SAMPLE_BYTES) : std::vector<uint8_t>{};
            replay(dut, name, packet, raw, status, expected_pixels, fault_offset, stalled,
                   argc == 3 && stalled ? &committed : nullptr);
        }
        require(cases.eof(), "bad frame case list");
    }
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
