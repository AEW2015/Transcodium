#include "Vav1_camera_bank_a_packet_tb.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
constexpr unsigned luma_bytes = 1920 * 1080;
constexpr unsigned frame_bytes = luma_bytes * 3 / 2;
constexpr unsigned words_per_tile = 261120;

void require(bool okay, const char *message) {
    if (!okay) throw std::runtime_error(message);
}

struct Read {
    bool pending = false, stalled = false;
    uint64_t previous_address = 0, latency_sum = 0;
    unsigned accepted = 0, available = 0, count = 0, ar_stalls = 0, r_stalls = 0;
    unsigned min_latency = std::numeric_limits<unsigned>::max(), max_latency = 0;
    std::array<uint32_t, 8> data{};
};

struct SourcePort {
    bool outstanding = false;
    unsigned requests = 0, responses = 0;
};

class Bench {
    Vav1_camera_bank_a_packet_tb dut;
    const unsigned minimum_delay, jitter;

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        require(!dut.frame_error, "camera/Bank A RTL reported an error");
    }

    static unsigned source_offset(uint64_t address, uint64_t y, uint64_t uv) {
        if (address >= y && address + 32 <= y + luma_bytes) return address - y;
        if (address >= uv && address + 32 <= uv + frame_bytes - luma_bytes) return luma_bytes + address - uv;
        throw std::runtime_error("native read escaped the bound Y/UV surface");
    }

public:
    Bench(unsigned latency, unsigned spread) : minimum_delay(latency), jitter(spread) {
        dut.clk = 0;
        dut.rst = 1;
        dut.frame_start_valid = 0;
        dut.arready = 0;
        dut.rvalid = 0;
        dut.rid = 2;
        dut.rlast = 1;
        dut.rresp = 0;
        dut.out_ready = 0;
        dut.frame_done_ready = 0;
        dut.eval();
        tick();
        dut.rst = 0;
    }

    void frame(const std::vector<uint8_t> &pixels, const std::vector<uint8_t> &expected,
               const std::array<uint8_t, 5> &header, unsigned index) {
        const uint64_t y = 0x00100020 + (index & 1) * 0x00600000;
        const uint64_t uv = 0x02100060 - (index & 1) * 0x00600000;
        dut.surface_y = y;
        dut.surface_uv = uv;
        dut.order_hint = header[0];
        dut.disable_frame_end_update_cdf = header[1];
        dut.context_update_tile_id = header[2];
        dut.loop_filter_sharpness = header[3];
        dut.loop_filter_delta_enabled = header[4];
        dut.frame_start_valid = 1;
        dut.eval();
        require(dut.frame_start_ready, "frame could not bind a new surface");
        tick();
        // Keep offering a different surface until completion. Its address
        // must never reach the live frame and must not be accepted early.
        dut.surface_y = y + 0x00280000;
        dut.surface_uv = uv + 0x00280000;
        Read bank;
        std::array<SourcePort, 2> sources{};
        size_t emitted = 0;
        unsigned last_transfer = 0, output_stalls = 0, release_cycle = 0, packet_last_cycle = 0;
        unsigned done_delay = 0;
        uint8_t held_byte = 0;
        bool held = false, held_last = false;
        const unsigned watchdog = 6000000 + 200000 * (minimum_delay + jitter + 4);
        for (unsigned cycle = 1; cycle <= watchdog; ++cycle) {
            dut.arready = !bank.pending && cycle % 5 != 0;
            dut.rvalid = bank.pending && cycle >= bank.available;
            for (unsigned word = 0; word < 8; ++word) dut.rdata[word] = bank.data[word];
            dut.out_ready = cycle % 7 != 3;
            dut.eval();
            require(!dut.frame_start_ready, "accepted a new binding while the previous lease was still active");
            if (bank.stalled)
                require(dut.arvalid && dut.araddr == bank.previous_address && dut.arid == 2 && dut.arlen == 0,
                        "native AR changed under backpressure");
            if (dut.arvalid) {
                require(!bank.pending && !(dut.araddr & 31) && dut.arid == 2 && dut.arlen == 0,
                        "unexpected native line request");
                if (dut.arready) {
                    const unsigned offset = source_offset(dut.araddr, y, uv);
                    for (unsigned word = 0; word < 8; ++word) {
                        bank.data[word] = 0;
                        for (unsigned byte = 0; byte < 4; ++byte)
                            bank.data[word] |= uint32_t(pixels[offset + 4 * word + byte]) << (8 * byte);
                    }
                    bank.pending = true;
                    bank.accepted = cycle;
                    bank.available = cycle + minimum_delay + (bank.count * 17 + index * 3) % (jitter + 1);
                    ++bank.count;
                    last_transfer = cycle;
                }
            }
            bank.stalled = dut.arvalid && !dut.arready;
            bank.previous_address = dut.araddr;
            bank.ar_stalls += bank.stalled;
            bank.r_stalls += dut.rvalid && !dut.rready;
            if (dut.rvalid && dut.rready) {
                require(bank.pending && cycle >= bank.available, "native line response preceded its scheduled return");
                const unsigned latency = cycle - bank.accepted;
                bank.latency_sum += latency;
                bank.min_latency = std::min(bank.min_latency, latency);
                bank.max_latency = std::max(bank.max_latency, latency);
                bank.pending = false;
                last_transfer = cycle;
            }
            for (unsigned tile = 0; tile < 2; ++tile) {
                auto &source = sources[tile];
                const unsigned mask = 1 << tile;
                if (dut.tile_response_fire & mask) {
                    require(source.outstanding && !release_cycle, "unexpected logical tile response");
                    source.outstanding = false;
                    ++source.responses;
                    last_transfer = cycle;
                }
                if (dut.tile_request_fire & mask) {
                    require(!source.outstanding && !release_cycle, "tile issued more than one word or issued beyond the fence");
                    source.outstanding = true;
                    ++source.requests;
                }
            }
            if (held)
                require(dut.out_valid && dut.out_byte == held_byte && dut.out_last == held_last,
                        "packet changed under backpressure");
            held = dut.out_valid && !dut.out_ready;
            held_byte = dut.out_byte;
            held_last = dut.out_last;
            output_stalls += held;
            if (dut.out_valid && dut.out_ready) {
                require(emitted < expected.size() && dut.out_byte == expected[emitted],
                        "Bank A packet differs at an accepted byte");
                ++emitted;
                require((emitted == expected.size()) == bool(dut.out_last), "packet ended at the wrong byte");
                if (dut.out_last) packet_last_cycle = cycle;
                last_transfer = cycle;
            }
            if (dut.source_release_fire) {
                require(!release_cycle && packet_last_cycle && cycle > packet_last_cycle && !bank.pending &&
                        emitted == expected.size(), "surface fence preceded the final packet or native response");
                for (const auto &source : sources)
                    require(!source.outstanding && source.requests == words_per_tile &&
                            source.responses == words_per_tile, "surface fence left tile word requests outstanding");
                release_cycle = cycle;
                last_transfer = cycle;
            }
            if (dut.frame_done_valid) {
                require(release_cycle && cycle > release_cycle && !bank.pending,
                        "completion preceded surface retirement");
                if (++done_delay == 6) {
                    dut.frame_done_ready = 1;
                    dut.frame_start_valid = 0;
                    tick();
                    dut.frame_done_ready = 0;
                    std::cout << index << ' ' << emitted << ' ' << packet_last_cycle << ' ' << release_cycle << ' '
                              << cycle << ' ' << sources[0].responses << ' ' << sources[1].responses << ' '
                              << bank.count << ' ' << bank.latency_sum << ' ' << bank.min_latency << ' '
                              << bank.max_latency << ' ' << bank.ar_stalls << ' ' << bank.r_stalls << ' '
                              << output_stalls << ' ' << y << ' ' << uv << std::endl;
                    return;
                }
            }
            if (cycle - last_transfer > 30000) {
                std::cerr << "Frame " << index << ", cycle " << cycle << ", reads " << bank.count
                          << ", logical responses " << sources[0].responses << '/' << sources[1].responses
                          << ", packet bytes " << emitted << '\n';
                throw std::runtime_error("Bank A packet stopped making transfers");
            }
            tick();
        }
        throw std::runtime_error("Bank A packet replay exceeded the frame watchdog");
    }
};
}

int main(int argc, char **argv) try {
    if (argc != 6) return 2;
    std::ifstream capture(argv[1], std::ios::binary), fixture(argv[2], std::ios::binary);
    require(capture && fixture, "missing camera or reference packet input");
    const unsigned frames = std::stoul(argv[3]), latency = std::stoul(argv[4]), jitter = std::stoul(argv[5]);
    require(latency > 0 && latency <= 512 && jitter <= 512, "read latency is out of the bounded test range");
    Bench bench(latency, jitter);
    std::vector<uint8_t> pixels(frame_bytes);
    for (unsigned frame = 0; frame < frames; ++frame) {
        std::array<uint8_t, 5> header;
        std::array<uint8_t, 4> size;
        require(bool(capture.read(reinterpret_cast<char *>(pixels.data()), frame_bytes)), "incomplete camera frame");
        require(bool(fixture.read(reinterpret_cast<char *>(header.data()), header.size())) &&
                bool(fixture.read(reinterpret_cast<char *>(size.data()), size.size())), "truncated packet fixture");
        const uint32_t size_value = uint32_t(size[0]) | (uint32_t(size[1]) << 8) |
                                    (uint32_t(size[2]) << 16) | (uint32_t(size[3]) << 24);
        require(size_value > 0 && size_value <= 65536, "invalid packet length");
        std::vector<uint8_t> expected(size_value);
        require(bool(fixture.read(reinterpret_cast<char *>(expected.data()), expected.size())), "missing packet bytes");
        bench.frame(pixels, expected, header, frame);
    }
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
