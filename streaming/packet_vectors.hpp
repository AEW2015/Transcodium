#pragma once

#include <array>
#include <cstdint>
#include <vector>

namespace stream_vectors {

using Bytes = std::vector<uint8_t>;
constexpr std::array names{
    "RTP/UDP", "RTSP", "GigE Vision", "USB UVC", "ST 2110-20", "ST 2110-22",
    "NDI", "SRT", "RTMP", "MPEG-TS", "WebRTC", "HLS", "MPEG-DASH"
};

struct Packet {
    Bytes input, expected;
    unsigned size, row = 17, offset = 42;
    unsigned seq, id, stamp, metadata;
    bool marker, fid;
};

inline void be(Bytes& out, unsigned value, unsigned count) {
    for (unsigned index = count; index > 0; --index)
        out.push_back(value >> (8 * (index - 1)));
}

inline Packet packet(int mode, int lane, unsigned index) {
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

}  // namespace stream_vectors
