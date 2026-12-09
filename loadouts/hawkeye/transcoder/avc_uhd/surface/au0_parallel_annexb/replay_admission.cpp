#include "Vavc_uhd_au0_annexb_admission.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
constexpr unsigned lanes = 8;
constexpr uint64_t timeout = 8000000;

void require(bool valid, const std::string& message) {
    if (!valid) throw std::runtime_error(message);
}

std::vector<uint8_t> from_hex(const std::string& hex) {
    require(hex.size() % 2 == 0, "partial hex byte");
    std::vector<uint8_t> result;
    for (std::size_t i = 0; i < hex.size(); i += 2)
        result.push_back(std::stoul(hex.substr(i, 2), nullptr, 16));
    return result;
}

// Extract uint32_t or a narrower field from Verilator's little-endian wide port.
template<std::size_t N>
uint32_t get(const VlWide<N>& port, unsigned bit, unsigned width) {
    const unsigned word = bit / 32, shift = bit % 32;
    uint64_t value = port[word] >> shift;
    if (shift + width > 32)
        value |= uint64_t(port[word + 1]) << (32 - shift);
    return value & ((uint64_t(1) << width) - 1);
}

struct Expected {
    unsigned qp, cabac_start;
    int cb_offset, cr_offset;
    std::vector<uint8_t> i16, i8, cb, cr, rbsp;
};

std::array<Expected, lanes> expected_lanes(const char* path) {
    std::ifstream file(path);
    std::array<Expected, lanes> result;
    for (auto& item : result) {
        std::string line, i16, i8, cb, cr, rbsp;
        unsigned au, first_mb, offset, prefix_count, blocks;
        require(bool(std::getline(file, line)), "missing original vector header");
        std::istringstream header(line);
        require(bool(header >> au >> first_mb >> item.qp >> offset >> prefix_count >>
                     item.cabac_start >> item.cb_offset >> item.cr_offset >>
                     i16 >> i8 >> cb >> cr >> rbsp >> blocks), "invalid original vector header");
        require(au == 0 && blocks >= 3840 && blocks <= 4080, "unexpected source coverage");
        item.i16 = from_hex(i16);
        item.i8 = from_hex(i8);
        item.cb = from_hex(cb);
        item.cr = from_hex(cr);
        item.rbsp = from_hex(rbsp);
        for (unsigned block = 0; block < blocks; ++block)
            require(bool(std::getline(file, line)), "missing original vector block");
    }
    return result;
}

template<std::size_t N>
void weights(const VlWide<N>& matrix, const std::vector<uint8_t>& expected) {
    require(expected.size() == N * 4, "invalid reference matrix width");
    for (unsigned byte = 0; byte < expected.size(); ++byte)
        require(get(matrix, byte * 8, 8) == expected[expected.size() - byte - 1],
                "live PPS matrix differs");
}

struct Pending {
    uint64_t response_at = 0;
    uint32_t word = 0;
    bool fault = false;
};

struct Replay {
    Vavc_uhd_au0_annexb_admission dut;
    uint64_t cycle = 0;
    void tick() {
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
        ++cycle;
    }
    void clear_ports() {
        dut.load_valid = dut.byte_valid = dut.byte_last = 0;
        dut.spool_write_ready = dut.spool_write_drained = dut.spool_write_error = 0;
        dut.admitted_ready = dut.reject_ready = dut.picture_retired = 0;
        dut.lane_event_ready = dut.lane_data_ready = 0;
        dut.spool_read_ready = dut.spool_response_valid = dut.spool_response_error = 0;
    }
    explicit Replay() {
        clear_ports();
        dut.reset = 1;
        tick();
        dut.reset = 0;
    }

    void scan(const std::vector<uint8_t>& raw, unsigned size, std::vector<uint32_t>& spool,
              bool stalled, bool reject) {
        clear_ports();
        dut.clk = 0;
        dut.eval();
        require(dut.load_ready, "slot failed to clear");
        dut.load_valid = 1;
        tick();
        dut.load_valid = 0;
        const uint64_t start = cycle;
        uint64_t last_byte = 0, last_write = 0;
        unsigned byte = 0;
        bool holding = false;
        while (cycle - start < timeout) {
            holding = holding || (byte < size && (!stalled || cycle % 61 != 17));
            dut.byte_valid = holding;
            dut.byte_data = byte < size ? raw[byte] : 0;
            dut.byte_last = holding && byte + 1 == size;
            dut.spool_write_ready = !stalled || (cycle % 23 < 20);
            dut.spool_write_drained = last_byte && cycle >= last_byte + 23 && cycle >= last_write + 19;
            dut.clk = 0;
            dut.eval();
            require(dut.lane_event_valid == 0 && dut.spool_read_valid == 0, "lane before admission");
            if (dut.byte_valid && dut.byte_ready) {
                holding = false;
                if (++byte == size) last_byte = cycle;
            }
            if (dut.spool_write_valid && dut.spool_write_ready) {
                require(dut.spool_write_addr == spool.size(), "spool writes out of order");
                require((dut.spool_write_data >> 27) == 0, "invalid saved record");
                spool.push_back(dut.spool_write_data);
                last_write = cycle;
            }
            if (dut.admitted_valid || dut.reject_valid) {
                require(last_byte && dut.spool_write_drained, "published before complete fenced input");
                require(bool(dut.reject_valid) == reject, reject ? "truncated AU admitted" : "original AU rejected");
                std::cout << "SCAN " << stalled << ' ' << reject << ' ' << byte << ' ' << spool.size()
                          << ' ' << last_byte - start << ' ' << cycle - start << '\n';
                dut.reject_ready = reject;
                dut.admitted_ready = !reject;
                tick();
                return;
            }
            tick();
        }
        throw std::runtime_error("input scan did not retire");
    }

    void distribute(const std::vector<uint32_t>& spool,
                    const std::array<Expected, lanes>& oracle, bool stalled, bool read_fault) {
        std::array<unsigned, lanes> bytes{}, tokens{};
        std::array<unsigned, lanes> stalled_address{};
        std::array<Pending, lanes> pending{};
        unsigned headers = 0, last = 0, read_mask = 0, read_stalled = 0, peak_reads = 0, fault_tokens = 0;
        unsigned retired_reads = 0, stale_reads = 0;
        bool cancel = false;
        const uint64_t start = cycle;
        while (cycle - start < timeout) {
            dut.lane_event_ready = 0xff;
            dut.lane_data_ready = 0xff;
            dut.spool_read_ready = 0xff;
            dut.spool_response_valid = dut.spool_response_error = 0;
            dut.picture_retired = cancel;
            for (unsigned lane = 0; lane < lanes; ++lane) {
                const unsigned bit = 1U << lane;
                if (stalled && (cycle + 3 * lane) % 17 < 4) dut.lane_event_ready &= ~bit;
                if (stalled && (cycle + 7 * lane) % 23 < 9) dut.lane_data_ready &= ~bit;
                if (stalled && (cycle + 5 * lane) % 19 < 6) dut.spool_read_ready &= ~bit;
                if ((read_mask & bit) && cycle >= pending[lane].response_at) {
                    dut.spool_response_valid |= bit;
                    if (pending[lane].fault) dut.spool_response_error |= bit;
                    dut.spool_response_data[lane] = pending[lane].word;
                }
            }
            dut.clk = 0;
            dut.eval();
            if (cancel) {
                require(!(dut.spool_read_valid & ~read_stalled) && !(dut.lane_event_valid | dut.lane_data_valid),
                        "canceled lane still forwarding");
                require(!(read_mask | read_stalled) || !dut.load_ready, "reused spool slot before response drain");
            }
            for (unsigned lane = 0; lane < lanes; ++lane) {
                const unsigned bit = 1U << lane;
                const auto& expected = oracle[lane];
                const auto address = get(dut.spool_read_addr, lane * 22, 22);
                if (read_stalled & bit)
                    require((dut.spool_read_valid & bit) && stalled_address[lane] == address,
                            "lost or changed stalled external read");
                stalled_address[lane] = address;
                if (dut.lane_event_valid & dut.lane_event_ready & bit) {
                    require(!(headers & bit), "duplicate header");
                    require(dut.cb_offset == expected.cb_offset && dut.cr_offset == expected.cr_offset,
                            "live PPS QP offset differs");
                    weights(dut.i16_weights, expected.i16);
                    weights(dut.i8_weights, expected.i8);
                    weights(dut.cb_weights, expected.cb);
                    weights(dut.cr_weights, expected.cr);
                    require(((dut.lane_event_qp >> (lane * 6)) & 63) == expected.qp, "slice QP differs");
                    require(((dut.lane_event_cabac_start >> (lane * 5)) & 31) == expected.cabac_start,
                            "CABAC start differs");
                    const unsigned count = (dut.lane_event_count >> (lane * 5)) & 31;
                    require(count >= 16 && count <= 18 && !(dut.lane_event_prefix_last & bit),
                            "unexpected prefix termination");
                    for (unsigned i = 0; i < count; ++i)
                        require(get(dut.lane_event_prefix, lane * 144 + 8 * (count - 1 - i), 8) ==
                                expected.rbsp.at(bytes[lane]++), "prefix differs");
                    headers |= bit;
                }
                if (dut.spool_read_valid & dut.spool_read_ready & bit) {
                    require((headers & bit) && !(read_mask & bit) && !(last & bit), "unexpected lane request");
                    const bool inject = read_fault && lane == 2 && tokens[lane] == 1;
                    const auto delay = !stalled ? 1 : (inject ? 1 : 3 + (lane + cycle) % 11);
                    pending[lane] = {cycle + delay, spool.at(address), inject};
                    read_mask |= bit;
                }
                if (dut.spool_response_valid & dut.spool_response_ready & bit) {
                    require(read_mask & bit, "unmatched response");
                    read_mask &= ~bit;
                    ++retired_reads;
                    if (cancel) ++stale_reads;
                }
                if (dut.lane_data_valid & dut.lane_data_ready & bit) {
                    require((headers & bit) && !(last & bit), "misordered or duplicate tail");
                    const unsigned count = (dut.lane_data_count >> (lane * 2)) & 3;
                    const uint32_t payload = get(dut.lane_data, lane * 24, 24);
                    if (dut.lane_data_error & bit) {
                        require(read_fault && lane == 2 && (dut.lane_data_last & bit) && !count && !payload,
                                "wrong lane error record");
                        ++fault_tokens;
                        cancel = true;
                    } else {
                        for (unsigned i = 0; i < count; ++i)
                            require(((payload >> (i * 8)) & 255) == expected.rbsp.at(bytes[lane]++),
                                    "tail differs");
                        if (dut.lane_data_last & bit)
                            require(bytes[lane] == expected.rbsp.size(), "early lane terminal");
                    }
                    last |= dut.lane_data_last & bit;
                    ++tokens[lane];
                }
            }
            read_stalled = dut.spool_read_valid & ~dut.spool_read_ready;
            peak_reads = std::max(peak_reads, unsigned(__builtin_popcount(read_mask)));
            if (!cancel && dut.distribution_done) {
                require(!read_fault && last == 0xff && headers == 0xff && !read_mask &&
                        retired_reads == spool.size(), "unexpected distribution completion");
                std::cout << "DISTRIBUTION " << stalled << ' ' << (cycle - start) << ' '
                          << retired_reads << ' ' << peak_reads;
                for (unsigned lane = 0; lane < lanes; ++lane)
                    std::cout << ' ' << bytes[lane] << ' ' << tokens[lane];
                std::cout << '\n';
                cancel = true;
            }
            if (dut.load_ready) {
                if (read_fault) {
                    require(fault_tokens == 1 && stale_reads > 0, "fault probe did not drain pending lanes");
                    std::cout << "FAULT " << fault_tokens << ' ' << stale_reads << '\n';
                }
                return;
            }
            tick();
        }
        throw std::runtime_error("distribution did not retire");
    }
};
}

int main(int argc, char** argv) {
    try {
        require(argc == 3, "expected original Annex B and AU0 native vectors");
        const auto expected = expected_lanes(argv[2]);
        std::ifstream source(argv[1], std::ios::binary);
        const std::vector<uint8_t> raw{std::istreambuf_iterator<char>(source), {}};
        require(raw.size() == 2227972, "unexpected original AU0 byte count");
        Replay replay;
        std::vector<uint32_t> spool;
        replay.scan(raw, raw.size(), spool, false, false);
        replay.distribute(spool, expected, false, false);
        spool.clear();
        replay.scan(raw, raw.size(), spool, true, false);
        replay.distribute(spool, expected, true, false);
        spool.clear();
        replay.scan(raw, raw.size(), spool, true, false);
        replay.distribute(spool, expected, true, true);
        spool.clear();
        replay.scan(raw, 4096, spool, true, true);
        std::cout << "PASS\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
