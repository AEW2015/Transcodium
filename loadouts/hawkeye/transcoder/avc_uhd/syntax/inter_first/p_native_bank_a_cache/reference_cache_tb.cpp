#include "Vavc_bank_a_reference_cache.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using Beat = std::array<uint32_t, 8>;
using Window = std::vector<unsigned>;
using Lane = std::vector<Window>;
constexpr unsigned picture_bytes = 12441600;
constexpr unsigned source_reads = 1708745;
constexpr uint64_t base_address = UINT64_C(0x130000000);

void check(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

std::array<Lane, 8> source_windows(const char* filename) {
    std::ifstream input(filename);
    check(bool(input), "missing verified native reference trace");
    std::array<Lane, 8> lanes;
    unsigned slice = 0, count = 0;
    bool open = false;
    for (char tag; input >> tag;) {
        unsigned cycle;
        input >> cycle;
        if (tag == 'S') {
            unsigned address;
            input >> address;
            check(!open && slice < lanes.size(), "invalid native slice boundary");
            ++slice;
        } else if (tag == 'W') {
            check(!open && slice > 0, "invalid native reference window open");
            lanes[slice - 1].emplace_back();
            open = true;
        } else if (tag == 'Q') {
            unsigned offer, plane, x, y;
            input >> offer >> plane >> x >> y;
            check(open && plane < 3 && x % 32 == 0 && offer <= cycle &&
                  x < (plane ? 1920u : 3840u) && y < (plane ? 1080u : 2160u), "invalid native reference beat");
            constexpr unsigned luma_bytes = 3840 * 2160, chroma_bytes = 1920 * 1080;
            const auto start = plane ? luma_bytes + (plane - 1) * chroma_bytes : 0;
            lanes[slice - 1].back().push_back(start + y * (plane ? 1920 : 3840) + x);
            ++count;
        } else if (tag == 'E') {
            check(open && !lanes[slice - 1].back().empty(), "native reference window retired empty");
            open = false;
        } else {
            check(tag == 'R' || tag == 'C', "invalid native reference event");
            std::string unused;
            std::getline(input, unused);
        }
    }
    check(input.eof() && slice == lanes.size() && !open && count == source_reads, "incomplete native reference trace");
    return lanes;
}

struct Stats {
    uint64_t cycles = 0;
    unsigned reads = 0, responses = 0, logical = 0, peak = 0;
    unsigned ar_stalls = 0, response_stalls = 0;
};

struct Test {
    struct Transfer { uint64_t due, address; };
    struct Expected { Beat data; unsigned status; };
    Vavc_bank_a_reference_cache dut;
    const std::vector<uint8_t>& source;
    std::deque<Transfer> bank;
    std::deque<Expected> expected;
    Stats stats;
    bool blocked_ar = false, blocked_output = false, stalled;
    uint64_t held_address = 0;
    Expected held_output{};
    uint32_t version = 0;
    unsigned changed_low_byte = 0;
    bool fault_next = false;

    explicit Test(const std::vector<uint8_t>& raster, bool backpressure) : source(raster), stalled(backpressure) {
        dut.reset = 1;
        dut.clk = 0;
        dut.request_valid = 0;
        dut.generation_valid = 0;
        dut.bank_rvalid = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
        dut.reset = 0;
    }

    Beat read(uint64_t address) const {
        check(address >= base_address && address - base_address <= source.size() - 32 && !(address & 31),
              "bank transferred an address outside the native AU0 slot");
        const auto offset = address - base_address;
        Beat result{};
        for (unsigned word = 0; word < result.size(); ++word)
            for (unsigned byte = 0; byte < 4; ++byte)
                result[word] |= uint32_t(source[offset + 4 * word + byte]) << (8 * byte);
        if (!offset) result[0] ^= changed_low_byte;
        return result;
    }

    struct Handshake { bool request, generation; };

    Handshake tick(bool request = false, uint64_t address = base_address, bool install = false,
                   uint32_t generation = 0) {
        const auto now = stats.cycles++;
        dut.clk = 0;
        dut.generation = generation;
        dut.generation_valid = install;
        dut.request_valid = request;
        dut.request_address = address;
        dut.bank_arready = !stalled || now % 7 >= 2;
        dut.response_ready = !stalled || now % 11 >= 4;
        dut.bank_rvalid = !bank.empty() && bank.front().due <= now;
        dut.bank_rlast = 1;
        dut.bank_rresp = fault_next ? 2 : 0;
        if (dut.bank_rvalid) {
            const auto response = read(bank.front().address);
            for (unsigned word = 0; word < response.size(); ++word) dut.bank_rdata[word] = response[word];
        }
        dut.eval();
        if (blocked_ar) check(dut.bank_arvalid && dut.bank_araddr == held_address, "bank AR changed while stalled");
        blocked_ar = dut.bank_arvalid && !dut.bank_arready;
        if (blocked_ar) {
            held_address = dut.bank_araddr;
            ++stats.ar_stalls;
        }
        Beat actual{};
        if (dut.response_valid)
            for (unsigned word = 0; word < actual.size(); ++word) actual[word] = dut.response_data[word];
        if (blocked_output)
            check(dut.response_valid && held_output.data == actual && held_output.status == dut.response_status,
                  "lane response changed while stalled");
        blocked_output = dut.response_valid && !dut.response_ready;
        if (blocked_output) {
            held_output = {actual, dut.response_status};
            ++stats.response_stalls;
        }
        if (dut.bank_rvalid && dut.bank_rready) {
            bank.pop_front();
            fault_next = false;
        }
        const bool admitted = request && dut.request_ready;
        if (dut.bank_arvalid && dut.bank_arready) {
            check(admitted && dut.bank_araddr == address, "bank AR did not match its native logical request");
            bank.push_back({now + 9 + stats.reads % 5, address});
            ++stats.reads;
        }
        if (admitted) {
            const bool bad = address & 31;
            expected.push_back({bad ? Beat{} : read(address), bad || fault_next ? 2u : 0u});
            ++stats.logical;
            stats.peak = std::max(stats.peak, unsigned(expected.size()));
        }
        if (dut.response_valid) {
            check(!expected.empty() && expected.front().data == actual && expected.front().status == dut.response_status,
                  "ordered RTL read did not match the exact requested native AU0 samples");
            if (dut.response_ready) {
                expected.pop_front();
                ++stats.responses;
            }
        }
        const Handshake accepted{admitted, install && dut.generation_ready};
        dut.clk = 1;
        dut.eval();
        check(expected.size() <= 4 && bank.size() <= 4 && now < 100000000, "native cache credit or runtime bound exceeded");
        return accepted;
    }

    void install(uint32_t identity) {
        while (!tick(false, base_address, true, identity).generation) {}
        version = identity;
    }

    void one(uint64_t address) {
        while (!tick(true, address).request) {}
        while (!expected.empty()) tick();
    }

    void window(const Window& requests) {
        unsigned offered = 0;
        while (offered < requests.size()) {
            if (tick(true, base_address + requests[offered]).request) ++offered;
        }
        while (!expected.empty()) tick();
    }

    void directed() {
        install(42);
        one(base_address);
        check(stats.reads == 1, "first reference request did not miss");
        for (unsigned i = 0; i < 32; ++i) tick();
        install(42);
        one(base_address);
        check(stats.reads == 1, "reannounced identity discarded a valid reference");

        while (!tick(true, base_address + 32).request) {}
        check(!tick(false, base_address, true, 43).generation, "generation advanced before outstanding reads drained");
        install(43);
        changed_low_byte = 0x80;
        one(base_address);
        check(stats.reads == 3, "new generation reused stale pixels at the same address");

        fault_next = true;
        one(base_address + 64);
        one(base_address + 64);
        one(base_address + 64);
        check(stats.reads == 5 && !dut.protocol_error, "errored memory beat was cached or misreported");

        one(base_address + 1);
        check(dut.protocol_error && stats.reads == 5, "unaligned logical request escaped to Bank A");
    }
};
}

int main(int argc, char** argv) try {
    check(argc == 4, "expected original ordered-refill trace, native AU0 I420 and gap flag");
    const auto lanes = source_windows(argv[1]);
    std::vector<uint8_t> reference(picture_bytes);
    std::ifstream frame(argv[2], std::ios::binary);
    check(bool(frame.read(reinterpret_cast<char*>(reference.data()), reference.size())) &&
          frame.peek() == std::ifstream::traits_type::eof(), "incorrect native AU0 pixel extent");
    const bool stalled = std::stoi(argv[3]) != 0;
    Test directed(reference, stalled);
    directed.directed();
    Test native(reference, stalled);
    for (unsigned lane = 0; lane < lanes.size(); ++lane) {
        const auto before = native.stats;
        native.install(lane);
        for (const auto& window : lanes[lane]) native.window(window);
        const auto after = native.stats;
        std::cout << lane << ' ' << after.logical - before.logical << ' ' << after.reads - before.reads << ' '
                  << after.cycles - before.cycles << '\n';
    }
    const auto& stats = native.stats;
    check(!native.dut.protocol_error && native.bank.empty() && native.expected.empty() &&
          stats.logical == source_reads && stats.responses == source_reads && stats.reads < stats.logical && stats.peak == 4,
          "missing native cache responses, reuse, or full credit exercise");
    check(!stalled || (stats.ar_stalls && stats.response_stalls), "stalled replay did not exercise both backpressure paths");
    std::cout << stats.logical << ' ' << stats.reads << ' ' << stats.responses << ' ' << stats.peak << ' '
              << stats.ar_stalls << ' ' << stats.response_stalls << ' ' << stats.cycles << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
