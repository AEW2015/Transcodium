#include "Vstream_bank.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

using Bytes = std::vector<uint8_t>;
constexpr int lanes = 4;
constexpr std::array names{
    "RTP/UDP", "RTSP", "GigE Vision", "USB UVC", "ST 2110-20", "ST 2110-22",
    "NDI", "SRT", "RTMP", "MPEG-TS", "WebRTC", "HLS", "MPEG-DASH"
};

double sc_time_stamp() { return 0; }

void require(bool condition, std::string_view message) {
    if (!condition)
        throw std::runtime_error(std::string(message));
}

void tick(Vstream_bank& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

struct Packet {
    Bytes input, expected;
    unsigned size, row = 17, offset = 42;
    unsigned seq, id, stamp, metadata;
    bool marker, fid;
};

void be(Bytes& out, unsigned value, unsigned count) {
    for (unsigned index = count; index > 0; --index)
        out.push_back(value >> (8 * (index - 1)));
}

Packet packet(int mode, int lane, unsigned index) {
    Packet p;
    p.size = 1 + (index * 17 + lane * 7) % 110;
    p.seq = (0xfffe + index + lane * 11) & 0xffff;
    p.id = 0xabcd1200 + lane;
    p.stamp = 90000 + index * 3000 + lane;
    p.metadata = 0x80541223 + lane;
    p.marker = index % 2 == 0;
    p.fid = index % 3 == 0;
    if (mode == 4)
        p.size = 5 + 5 * (p.size % 30);
    if (mode == 7 || mode == 9 || mode == 11) {
        constexpr std::array lengths{1u, 11u, 181u, 182u, 183u, 184u};
        p.size = lengths[index % lengths.size()];
    }
    if (mode == 8 && index == 0)
        p.size = 128;
    if (mode == 6) {
        p.size = 2 + index % 4;
        p.row = 8 + 4 * lane;
        p.offset = p.row + 8 * (index % 3);
    }
    const unsigned input_size = mode == 6 ? p.size * p.offset : p.size;
    for (unsigned k = 0; k < input_size; ++k)
        p.input.push_back((k * 13 + lane * 37 + index * 17) & 255);

    if (mode == 1) {
        p.expected = {0x24, uint8_t(p.metadata)};
        be(p.expected, 12 + p.size, 2);
    }
    if (mode == 0 || mode == 1 || mode == 4 || mode == 5 || mode == 10) {
        p.expected.push_back(0x80);
        p.expected.push_back(96 + 128 * p.marker);
        be(p.expected, p.seq, 2);
        be(p.expected, p.stamp, 4);
        be(p.expected, p.id, 4);
    }
    switch (mode) {
    case 2:
        p.expected = {0, 0};
        be(p.expected, p.seq, 2);
        p.expected.push_back(3);
        be(p.expected, p.metadata, 3);
        break;
    case 3:
        p.expected = {2, uint8_t(128 + 2 * p.marker + p.fid)};
        break;
    case 4:
        be(p.expected, p.metadata, 2);
        be(p.expected, p.size, 2);
        be(p.expected, p.row, 2);
        be(p.expected, p.offset, 2);
        break;
    case 5:
        p.metadata = 0x80000000 | (p.marker ? 0x20000000 : 0)
                     | ((index % 32) << 24) | (index & 0x7ff);
        be(p.expected, p.metadata, 4);
        break;
    case 6:
        for (unsigned y = 0; y < p.size; ++y)
            p.expected.insert(p.expected.end(), p.input.begin() + y * p.offset,
                              p.input.begin() + y * p.offset + p.row);
        return p;
    case 7:
    case 9:
    case 11:
        p.expected = {0x47, uint8_t((p.marker ? 0x40 : 0) + ((p.id >> 8) & 31)),
                      uint8_t(p.id), uint8_t((p.size == 184 ? 0x10 : 0x30) + (p.seq & 15))};
        if (p.size < 184)
            p.expected.push_back(183 - p.size);
        if (p.size < 183) {
            p.expected.push_back(0);
            p.expected.resize(188 - p.size, 0xff);
        }
        break;
    case 8:
        p.expected = {6};
        be(p.expected, p.stamp, 3);
        be(p.expected, p.size, 3);
        p.expected.push_back(9);
        for (unsigned byte = 0; byte < 4; ++byte)
            p.expected.push_back(p.id >> (8 * byte));
        break;
    case 12:
        be(p.expected, p.size + 8, 4);
        p.expected.insert(p.expected.end(), {'m', 'd', 'a', 't'});
        break;
    }
    p.expected.insert(p.expected.end(), p.input.begin(), p.input.end());
    return p;
}

void descriptor(Vstream_bank& dut, int lane, int mode, const Packet& p) {
    unsigned bit = 1u << lane;
    dut.mode[lane] = mode;
    dut.size[lane] = p.size;
    dut.sequence_number[lane] = p.seq;
    dut.timestamp[lane] = p.stamp;
    dut.stream_id[lane] = p.id;
    dut.extra[lane] = p.metadata;
    dut.row[lane] = p.row;
    dut.offset[lane] = p.offset;
    dut.payload_type[lane] = 96;
    dut.marker = (dut.marker & ~bit) | (p.marker ? bit : 0);
    dut.frame_id = (dut.frame_id & ~bit) | (p.fid ? bit : 0);
}

void reset(Vstream_bank& dut) {
    dut.request_valid = 0;
    dut.input_valid = 0;
    dut.output_ready = 0;
    dut.rst = 1;
    tick(dut);
    dut.rst = 0;
    dut.eval();
    require(dut.request_ready == 15 && dut.output_valid == 0, "reset did not clear lanes");
}

void rejection_and_abort(Vstream_bank& dut) {
    const std::array bad_modes{4, 8, 9, 15};
    const std::array bad_sizes{9, 129, 185, 40};
    for (int lane = 0; lane < lanes; ++lane) {
        auto p = packet(0, lane, 0);
        p.size = bad_sizes[lane];
        descriptor(dut, lane, bad_modes[lane], p);
    }
    dut.request_valid = 15;
    tick(dut);
    require(dut.rejected == 15 && dut.request_ready == 15, "descriptor rejection");
    descriptor(dut, 0, 0, packet(0, 0, 0));
    dut.request_valid = 1;
    tick(dut);
    require(dut.output_valid == 1, "abort setup");
    reset(dut);
}

struct Metrics {
    unsigned cycles = 0, accepted = 0, output_bytes = 0;
    std::array<unsigned, lanes> last_cycle{}, max_packet_cycles{};
};

Metrics replay(Vstream_bank& dut, int mode, int streams, bool stalls) {
    constexpr unsigned packets = 24;
    std::mt19937 rng(0x2f5122);
    std::array<Packet, lanes> current{};
    std::array<unsigned, lanes> sent{}, received{}, completed{}, start{};
    std::array<bool, lanes> active{}, offered{}, held{};
    std::array<uint8_t, lanes> held_data{};
    Metrics m;
    reset(dut);
    while (true) {
        ++m.cycles;
        dut.request_valid = 0;
        dut.input_valid = 0;
        dut.output_ready = 0;
        for (int lane = 0; lane < streams; ++lane) {
            const unsigned bit = 1u << lane;
            const int route = mode < 0 ? (int(completed[lane]) + lane * 3) % names.size() : mode;
            if (!active[lane] && completed[lane] < packets && (dut.request_ready & bit)) {
                current[lane] = packet(route, lane, completed[lane]);
                descriptor(dut, lane, route, current[lane]);
                dut.request_valid |= bit;
                sent[lane] = received[lane] = 0;
                offered[lane] = false;
                start[lane] = m.cycles;
            }
            auto& p = current[lane];
            if (active[lane] && sent[lane] < p.input.size()) {
                offered[lane] = offered[lane] || !stalls || rng() % 5 != 0;
                if (offered[lane]) {
                    dut.input_valid |= bit;
                    dut.input_data[lane] = p.input[sent[lane]];
                }
            }
            if (!stalls || rng() % 4 != 0)
                dut.output_ready |= bit;
        }
        dut.eval();
        require(dut.rejected == 0, "unexpected descriptor rejection");
        for (int lane = 0; lane < streams; ++lane) {
            const unsigned bit = 1u << lane;
            auto& p = current[lane];
            const bool valid = dut.output_valid & bit;
            if (held[lane])
                require(valid && dut.output_data[lane] == held_data[lane], "stalled byte changed");
            held[lane] = valid && !(dut.output_ready & bit);
            held_data[lane] = dut.output_data[lane];
            if ((dut.input_valid & dut.input_ready) & bit) {
                ++sent[lane];
                offered[lane] = false;
            }
            if (valid && (dut.output_ready & bit)) {
                const auto pos = received[lane]++;
                require(pos < p.expected.size(), "extra output byte");
                require(dut.output_data[lane] == p.expected[pos],
                        "byte mismatch at lane " + std::to_string(lane) + " byte " + std::to_string(pos));
                require(bool(dut.output_first & bit) == (pos == 0), "first byte marker");
                require(bool(dut.output_last & bit) == (pos + 1 == p.expected.size()), "last byte marker");
                ++m.output_bytes;
                if (dut.output_last & bit) {
                    m.last_cycle[lane] = m.cycles;
                    const unsigned latency = m.cycles - start[lane];
                    if (latency > m.max_packet_cycles[lane])
                        m.max_packet_cycles[lane] = latency;
                }
            }
            if (active[lane] && sent[lane] == p.input.size() && received[lane] == p.expected.size()) {
                active[lane] = false;
                ++completed[lane];
            }
            if ((dut.request_valid & dut.request_ready) & bit) {
                active[lane] = true;
                ++m.accepted;
            }
        }
        tick(dut);
        unsigned total = 0;
        for (const auto count : completed)
            total += count;
        if (total == packets * unsigned(streams))
            break;
        require(m.cycles < 100000, "replay timeout");
    }
    require(m.accepted == packets * unsigned(streams), "descriptor count mismatch");
    return m;
}

unsigned sample(int lane, unsigned frame, unsigned line, unsigned position) {
    return (59 * lane + 17 * frame + 31 * line + 73 * position) & 1023;
}

struct SampleScore {
    unsigned count = 0, errors = 0, max_error = 0;
    uint64_t squared_error = 0;

    void compare(unsigned actual, unsigned reference) {
        const unsigned difference = actual > reference ? actual - reference : reference - actual;
        ++count;
        errors += difference != 0;
        if (difference > max_error)
            max_error = difference;
        squared_error += uint64_t(difference) * difference;
    }
};

bool raw_video(Vstream_bank& dut, unsigned fps, int streams, bool shared,
               unsigned width, unsigned height, unsigned frames) {
    constexpr unsigned clock_hz = 180000;
    constexpr unsigned fragment_pixels = 464;
    const unsigned period = fps ? clock_hz / fps : 0;
    std::array<unsigned, lanes> frame{}, row{}, column{}, input{}, output{}, first{}, last{};
    std::array<unsigned, lanes> misses{}, max_latency{}, packets{}, rtp_bytes{};
    std::array<Bytes, lanes> data{};
    std::array<uint64_t, lanes> bits{};
    std::array<bool, lanes> active{};
    std::array<std::array<SampleScore, 3>, lanes> scores{};
    reset(dut);
    unsigned cycle = 0;
    unsigned decoded_frames = 0;
    while (decoded_frames < frames * unsigned(streams)) {
        dut.request_valid = 0;
        dut.input_valid = 0;
        dut.output_ready = 0;
        for (int lane = 0; lane < streams; ++lane) {
            const unsigned bit = 1u << lane;
            if (frame[lane] == frames)
                continue;
            if (!active[lane] && (dut.request_ready & bit) && cycle >= frame[lane] * period) {
                Packet p{};
                const unsigned end = std::min(width, column[lane] + fragment_pixels);
                for (unsigned position = 2 * column[lane]; position < 2 * end; position += 4) {
                    uint64_t packed = 0;
                    for (unsigned j = 0; j < 4; ++j)
                        packed = (packed << 10) | sample(lane, frame[lane], row[lane], position + j);
                    for (int byte = 4; byte >= 0; --byte)
                        p.input.push_back(packed >> (8 * byte));
                }
                p.row = row[lane];
                p.offset = column[lane];
                p.size = p.input.size();
                p.seq = packets[lane] & 65535;
                p.metadata = packets[lane] >> 16;
                p.id = 0x12346500 + lane;
                p.stamp = frame[lane] * (90000 / (fps ? fps : 30));
                p.marker = row[lane] + 1 == height && end == width;
                descriptor(dut, lane, 4, p);
                data[lane] = std::move(p.input);
                input[lane] = output[lane] = 0;
                dut.request_valid |= bit;
            }
            if (active[lane] && input[lane] < data[lane].size()) {
                dut.input_valid |= bit;
                dut.input_data[lane] = data[lane][input[lane]];
            }
            if ((!shared || cycle % unsigned(streams) == unsigned(lane)) && cycle % 13 != 0)
                dut.output_ready |= bit;
        }
        dut.eval();
        require(dut.rejected == 0, "paced raw descriptor rejected");
        for (int lane = 0; lane < streams; ++lane) {
            const unsigned bit = 1u << lane;
            if ((dut.request_valid & dut.request_ready) & bit)
                active[lane] = true;
            if ((dut.input_valid & dut.input_ready) & bit)
                ++input[lane];
            if (!((dut.output_valid & dut.output_ready) & bit))
                continue;
            const unsigned position = output[lane]++;
            const unsigned value = dut.output_data[lane];
            ++rtp_bytes[lane];
            if (position == 1)
                require(bool(value & 128) == (row[lane] + 1 == height
                        && column[lane] + fragment_pixels >= width), "RTP frame marker");
            if (position >= 20) {
                const unsigned packed_byte = (position - 20) % 5;
                bits[lane] = (packed_byte == 0 ? 0 : bits[lane] << 8) | value;
                if (packed_byte == 4) {
                    const unsigned pos = 2 * column[lane] + (position - 20) / 5 * 4;
                    // RFC 4175 10-bit 4:2:2 pixel groups carry Cb, Y0, Cr, Y1.
                    constexpr std::array plane{1u, 0u, 2u, 0u};
                    for (unsigned j = 0; j < 4; ++j)
                        scores[lane][plane[j]].compare((bits[lane] >> (30 - 10 * j)) & 1023,
                                                       sample(lane, frame[lane], row[lane], pos + j));
                }
            }
            if (dut.output_last & bit) {
                require(position + 1 == 20 + data[lane].size(), "paced raw length");
                active[lane] = false;
                ++packets[lane];
                column[lane] += fragment_pixels;
                if (column[lane] < width)
                    continue;
                column[lane] = 0;
                if (++row[lane] == height) {
                    const unsigned release = fps ? frame[lane] * period : last[lane];
                    last[lane] = cycle + 1;
                    if (frame[lane] == 0)
                        first[lane] = last[lane];
                    const unsigned latency = last[lane] - release;
                    misses[lane] += fps && latency > period;
                    if (latency > max_latency[lane])
                        max_latency[lane] = latency;
                    row[lane] = 0;
                    ++frame[lane];
                    ++decoded_frames;
                }
            }
        }
        tick(dut);
        require(++cycle < (fps ? 500000u : 100000000u), "raw video timeout");
    }
    bool exact = true;
    for (int lane = 0; lane < streams; ++lane) {
        const auto& [y, cb, cr] = scores[lane];
        const unsigned errors = y.errors + cb.errors + cr.errors;
        exact = exact && errors == 0;
        if (!fps) {
            std::cout << width << ',' << height << ',' << streams << ',' << shared << ',' << lane << ','
                      << frame[lane] << ',' << cycle << ',' << last[lane] << ',' << max_latency[lane]
                      << ',' << packets[lane] << ',' << rtp_bytes[lane] << ','
                      << y.count + cb.count + cr.count << ',' << errors << '\n';
            continue;
        }
        const bool should_miss = shared && fps * unsigned(streams) > 120;
        require((misses[lane] != 0) == should_miss, "unexpected paced throughput or deadline result");
        const auto delivered = double((frames - 1) * clock_hz) / (last[lane] - first[lane]);
        std::cout << clock_hz << ',' << fps << ',' << streams << ',' << shared << ',' << lane << ','
                  << frame[lane] << ',' << misses[lane] << ',' << max_latency[lane] << ','
                  << delivered << ',' << errors;
        for (const auto& score : scores[lane])
            std::cout << ',' << score.count << ',' << score.errors << ',' << score.squared_error
                      << ',' << score.max_error;
        std::cout << '\n';
    }
    return exact;
}

int main(int argc, char** argv) {
    try {
        Vstream_bank dut;
        reset(dut);
        if (argc == 2 && std::string(argv[1]) == "raster") {
            std::cout << "width,height,lanes,shared_sink,lane,frames,run_cycles,lane_cycles,"
                         "max_frame_cycles,packets,rtp_bytes,samples,sample_errors\n";
            bool exact = true;
            for (const int count : {1, 2, 4})
                exact = raw_video(dut, 0, count, false, 1920, 1080, 2) && exact;
            exact = raw_video(dut, 0, 4, true, 1920, 1080, 2) && exact;
            return exact ? 0 : 1;
        }
        if (argc == 2 && std::string(argv[1]) == "cadence") {
            std::cout << "assumed_clock_hz,offered_fps,lanes,shared_sink,lane,decoded_frames,"
                         "deadline_misses,max_frame_latency_cycles,delivered_fps,sample_errors";
            for (const char* plane : {"y", "cb", "cr"})
                std::cout << ',' << plane << "_samples," << plane << "_errors," << plane
                          << "_squared_error," << plane << "_max_error";
            std::cout << '\n';
            bool exact = true;
            for (const unsigned fps : {30u, 60u, 120u})
                for (const int count : {1, 2, 4})
                    for (const bool shared : {false, true})
                        exact = raw_video(dut, fps, count, shared, 32, 12, 16) && exact;
            return exact ? 0 : 1;
        }
        if (argc != 1)
            return 2;
        rejection_and_abort(dut);
        std::cout << "method,lanes,stalls,packets,cycles,output_bytes,aggregate_bytes_per_cycle,"
                     "lane_last_cycles,lane_max_packet_cycles\n";
        for (int mode = -1; mode < int(names.size()); ++mode) {
            for (const int count : {1, 2, 4}) {
                for (const bool stalls : {false, true}) {
                    const auto m = replay(dut, mode, count, stalls);
                    std::cout << (mode < 0 ? "mixed" : names[mode]) << ',' << count << ',' << stalls
                              << ',' << m.accepted << ',' << m.cycles << ',' << m.output_bytes
                              << ',' << double(m.output_bytes) / m.cycles << ',';
                    for (int lane = 0; lane < count; ++lane)
                        std::cout << (lane ? "|" : "") << m.last_cycle[lane];
                    std::cout << ',';
                    for (int lane = 0; lane < count; ++lane)
                        std::cout << (lane ? "|" : "") << m.max_packet_cycles[lane];
                    std::cout << '\n';
                }
            }
        }
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
