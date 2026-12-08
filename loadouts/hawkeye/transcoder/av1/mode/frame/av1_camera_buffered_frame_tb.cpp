#include "Vav1_camera_buffered_frame.h"

#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
constexpr unsigned frame_size = 1920 * 1080 * 3 / 2;
constexpr unsigned requests_per_tile = 261120;

void require(bool okay, const char *message) {
    if (!okay) throw std::runtime_error(message);
}

struct BusRequest {
    bool pending = false;
    bool address_stalled = false;
    unsigned wait = 0;
    unsigned stalled_address = 0;
    unsigned count = 0;
    uint64_t data = 0;
};

class Bench {
    Vav1_camera_buffered_frame dut;

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        require(!dut.frame_error, "camera frame RTL reported an error");
    }

public:
    Bench() {
        dut.clk = 0;
        dut.rst = 1;
        dut.frame_start_valid = 0;
        dut.mem_req_ready = 0;
        dut.mem_rsp_valid = 0;
        dut.out_ready = 0;
        dut.frame_done_ready = 0;
        dut.eval();
        tick();
        dut.rst = 0;
    }

    void frame(const std::vector<uint8_t> &source, const std::vector<uint8_t> &expected,
               const std::array<uint8_t, 5> &header, unsigned index) {
        dut.order_hint = header[0];
        dut.disable_frame_end_update_cdf = header[1];
        dut.context_update_tile_id = header[2];
        dut.loop_filter_sharpness = header[3];
        dut.loop_filter_delta_enabled = header[4];
        dut.frame_start_valid = 1;
        dut.eval();
        require(dut.frame_start_ready, "encoder did not retire the previous frame");
        tick();
        dut.frame_start_valid = 0;
        std::array<BusRequest, 2> ports{};
        size_t emitted = 0;
        unsigned both_ports_busy = 0, output_stalls = 0, last_transfer = 0;
        uint8_t held_output = 0;
        bool held = false, held_last = false;
        for (unsigned cycle = 0; cycle < 8000000; ++cycle) {
            dut.mem_req_ready = dut.mem_rsp_valid = 0;
            for (unsigned tile = 0; tile < 2; ++tile) {
                auto &port = ports[tile];
                if (!port.pending && (cycle + tile * 3) % 11 != 2) dut.mem_req_ready |= 1 << tile;
                if (port.pending && !port.wait) {
                    dut.mem_rsp_valid |= 1 << tile;
                    dut.mem_rsp_data[tile] = port.data;
                }
            }
            dut.out_ready = cycle % 7 != 3;
            dut.eval();
            both_ports_busy += ports[0].pending && ports[1].pending;
            for (unsigned tile = 0; tile < 2; ++tile) {
                auto &port = ports[tile];
                const unsigned mask = 1 << tile;
                const bool request = (dut.mem_req_valid & mask) != 0;
                const unsigned address = dut.mem_req_address[tile];
                if (port.address_stalled)
                    require(request && address == port.stalled_address, "source changed a stalled memory address");
                port.address_stalled = request && !(dut.mem_req_ready & mask);
                port.stalled_address = address;
                if (request && (dut.mem_req_ready & mask)) {
                    require(!port.pending && !(address % 8) && address + 8 <= source.size(),
                            "source requested an unaligned or out-of-frame word");
                    port.data = 0;
                    for (unsigned byte = 0; byte < 8; ++byte)
                        port.data |= uint64_t(source[address + byte]) << (8 * byte);
                    port.pending = true;
                    port.wait = (cycle + tile) % 3;
                    ++port.count;
                    last_transfer = cycle;
                } else if (port.pending && port.wait) {
                    --port.wait;
                } else if ((dut.mem_rsp_valid & dut.mem_rsp_ready) & mask) {
                    port.pending = false;
                    last_transfer = cycle;
                }
            }
            if (held)
                require(dut.out_valid && dut.out_byte == held_output && dut.out_last == held_last,
                        "assembled OBU changed under backpressure");
            held = dut.out_valid && !dut.out_ready;
            held_output = dut.out_byte;
            held_last = dut.out_last;
            output_stalls += held;
            if (dut.out_valid && dut.out_ready) {
                require(emitted < expected.size() && dut.out_byte == expected[emitted],
                        "frame OBU differs from the independent reference");
                ++emitted;
                last_transfer = cycle;
                require((emitted == expected.size()) == bool(dut.out_last), "frame stream ended at the wrong byte");
            }
            if (dut.frame_done_valid) {
                require(emitted == expected.size() && !ports[0].pending && !ports[1].pending &&
                        ports[0].count == requests_per_tile && ports[1].count == requests_per_tile,
                        "incomplete dual-tile frame transaction");
                dut.frame_done_ready = 1;
                tick();
                dut.frame_done_ready = 0;
                std::cout << index << ' ' << emitted << ' ' << cycle + 1 << ' ' << ports[0].count << ' '
                          << ports[1].count << ' ' << both_ports_busy << ' ' << output_stalls << std::endl;
                return;
            }
            if (cycle - last_transfer > 20000) {
                std::cerr << "Frame " << index << ", cycle " << cycle << ", reads "
                          << ports[0].count << '/' << ports[1].count << ", pending "
                          << ports[0].pending << '/' << ports[1].pending << ", output bytes "
                          << emitted << '\n';
                throw std::runtime_error("camera frame stopped making transfers");
            }
            tick();
        }
        throw std::runtime_error("frame scheduler timed out");
    }
};
}

int main(int argc, char **argv) try {
    if (argc != 4) return 2;
    std::ifstream capture(argv[1], std::ios::binary), fixture(argv[2], std::ios::binary);
    require(capture && fixture, "missing camera or reference Frame OBU input");
    const unsigned frames = std::stoul(argv[3]);
    Bench bench;
    std::vector<uint8_t> pixels(frame_size);
    for (unsigned frame = 0; frame < frames; ++frame) {
        std::array<uint8_t, 5> header;
        std::array<uint8_t, 4> size;
        require(bool(capture.read(reinterpret_cast<char *>(pixels.data()), frame_size)), "incomplete camera frame");
        require(bool(fixture.read(reinterpret_cast<char *>(header.data()), header.size())) &&
                bool(fixture.read(reinterpret_cast<char *>(size.data()), size.size())), "truncated Frame OBU fixture");
        const uint32_t size_value = uint32_t(size[0]) | (uint32_t(size[1]) << 8) |
                                    (uint32_t(size[2]) << 16) | (uint32_t(size[3]) << 24);
        require(size_value > 0 && size_value <= 65536, "invalid Frame OBU fixture length");
        std::vector<uint8_t> obu(size_value);
        require(bool(fixture.read(reinterpret_cast<char *>(obu.data()), obu.size())), "missing Frame OBU bytes");
        bench.frame(pixels, obu, header, frame);
    }
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
