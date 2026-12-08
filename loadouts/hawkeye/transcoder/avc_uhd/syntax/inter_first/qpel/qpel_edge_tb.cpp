#include "Vavc_uhd_inter_partition_qpel_predict.h"

#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
constexpr std::array<unsigned, 3> width{3840, 1920, 1920};
constexpr std::array<unsigned, 3> height{2160, 1080, 1080};
constexpr std::array<unsigned, 3> offset{0, 3840 * 2160, 3840 * 2160 + 1920 * 1080};
constexpr unsigned reference_handle = 0x927b;

void require(bool condition, const char* explanation) {
    if (!condition) throw std::runtime_error(explanation);
}

struct Case {
    unsigned origin_x, origin_y;
    int left_x, left_y, right_x, right_y;
    std::array<uint8_t, 384> expected;
};

bool read_case(std::istream& input, Case& sample) {
    if (!(input >> sample.origin_x)) return false;
    input >> sample.origin_y >> sample.left_x >> sample.left_y >> sample.right_x >> sample.right_y;
    std::string pixels;
    input >> pixels;
    require(bool(input) && pixels.size() == 2 * sample.expected.size(), "invalid directed predictor vector");
    for (unsigned i = 0; i < sample.expected.size(); ++i)
        sample.expected[i] = std::stoul(pixels.substr(2*i, 2), nullptr, 16);
    return true;
}

class Predictor {
    Vavc_uhd_inter_partition_qpel_predict dut;

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

public:
    Predictor() {
        dut.clk = 0;
        dut.reset = 1;
        dut.start_valid = dut.fetch_ready = dut.fetch_response_valid = dut.fetch_response_error = dut.out_ready = 0;
        dut.eval();
        tick();
        dut.reset = 0;
        dut.eval();
    }

    std::array<unsigned, 4> check_pixels(const std::vector<uint8_t>& reference, const Case& sample, unsigned gap) {
        require(dut.start_ready, "previous predictor macroblock did not drain");
        dut.reference_handle = reference_handle;
        dut.origin_x = sample.origin_x;
        dut.origin_y = sample.origin_y;
        dut.split_8x16 = 1;
        dut.mv_x_qpel = sample.left_x;
        dut.mv_y_qpel = sample.left_y;
        dut.right_mv_x_qpel = sample.right_x;
        dut.right_mv_y_qpel = sample.right_y;
        dut.start_valid = 1;
        dut.eval();
        tick();
        dut.start_valid = 0;
        unsigned pos = 0, release_cycle = 0, reads = 0, edges = 0, output_stalls = 0, request_stalls = 0;
        bool outstanding = false, held_fetch = false, held_out = false;
        std::array<unsigned, 3> held_address{};
        uint8_t response = 0;
        for (unsigned cycle = 0; pos < sample.expected.size(); ++cycle) {
            require(cycle < 150000, "directed predictor timed out");
            dut.fetch_ready = cycle % (gap + 1) == 0;
            dut.fetch_response_valid = outstanding && cycle >= release_cycle;
            dut.fetch_response_pixel = response;
            dut.out_ready = cycle % (gap + 1) == gap;
            dut.eval();
            const std::array<unsigned, 3> address{dut.fetch_plane, dut.fetch_x, dut.fetch_y};
            if (held_fetch)
                require(dut.fetch_valid && address == held_address, "reference address changed under backpressure");
            held_fetch = dut.fetch_valid && !dut.fetch_ready;
            held_address = address;
            request_stalls += held_fetch;
            if (dut.fetch_valid && dut.fetch_ready) {
                const auto [plane, x, y] = address;
                require(!outstanding && dut.fetch_handle == reference_handle && plane < width.size() &&
                        x < width[plane] && y < height[plane], "invalid reference address or handle");
                ++reads;
                edges += (x == 0 || y == 0 || x + 1 == width[plane] || y + 1 == height[plane]);
                response = reference[offset[plane] + y * width[plane] + x];
                release_cycle = cycle + 1 + reads % (gap + 1);
                outstanding = true;
            }
            if (dut.fetch_response_valid && dut.fetch_response_ready) outstanding = false;
            if (held_out) require(dut.out_valid, "output dropped under backpressure");
            held_out = dut.out_valid && !dut.out_ready;
            output_stalls += held_out;
            if (dut.out_valid) {
                const unsigned plane = pos < 256 ? 0 : 1 + (pos - 256) / 64;
                const unsigned local = plane == 0 ? pos : (pos - 256) % 64;
                const unsigned size = plane == 0 ? 16 : 8;
                require(!outstanding && !dut.out_error && dut.out_plane == plane && dut.out_x == local % size &&
                        dut.out_y == local / size && dut.out_last == (pos + 1 == sample.expected.size()), "output framing differs");
                require(dut.out_pixel == sample.expected[pos], "directed quarter-pel sample differs from the reference model");
                if (dut.out_ready) ++pos;
            }
            tick();
        }
        return {reads, edges, request_stalls, output_stalls};
    }
};
}

int main(int argc, char** argv) try {
    require(argc == 4, "expected AU0 reference, directed test vectors and stall gap");
    std::ifstream image(argv[1], std::ios::binary);
    std::vector<uint8_t> reference((std::istreambuf_iterator<char>(image)), std::istreambuf_iterator<char>());
    require(reference.size() == 12441600, "invalid UHD I420 reference");
    std::ifstream vectors(argv[2]);
    require(bool(vectors), "could not open directed vectors");
    const unsigned gap = std::stoul(argv[3]);
    Predictor predictor;
    Case sample;
    unsigned cases = 0, reads = 0, edges = 0, request_stalls = 0, output_stalls = 0;
    while (read_case(vectors, sample)) {
        const auto [case_reads, case_edges, req, out] = predictor.check_pixels(reference, sample, gap);
        require(case_edges > 0, "directed case did not touch a picture edge");
        reads += case_reads;
        edges += case_edges;
        request_stalls += req;
        output_stalls += out;
        ++cases;
    }
    require(vectors.eof(), "invalid trailing directed predictor data");
    std::cout << cases << ' ' << 384 * cases << ' ' << reads << ' ' << edges << ' ' << request_stalls << ' ' << output_stalls << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
