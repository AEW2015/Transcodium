#ifndef HAWKEYE_AV1_RATE_CAPTURE_TRACE_H
#define HAWKEYE_AV1_RATE_CAPTURE_TRACE_H

#include <array>
#include <cstdint>
#include <fstream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

class Av1RateCapture {
    std::ofstream stream;
    std::vector<std::array<uint8_t, 4>> events;

    void write_u16(unsigned value) {
        if (value > std::numeric_limits<uint16_t>::max())
            throw std::runtime_error("AV1 coefficient trace field exceeds 16 bits");
        const std::array<uint8_t, 2> little_endian{uint8_t(value), uint8_t(value >> 8)};
        stream.write(reinterpret_cast<const char*>(little_endian.data()), little_endian.size());
    }

public:
    explicit Av1RateCapture(const std::string& path) : stream(path, std::ios::binary) {
        if (!stream) throw std::runtime_error("cannot open AV1 coefficient trace");
    }

    void accepted(unsigned kind, unsigned context, unsigned value, unsigned alphabet) {
        events.push_back({uint8_t(kind), uint8_t(context), uint8_t(value), uint8_t(alphabet)});
    }

    void block(unsigned frame, unsigned plane, unsigned y, unsigned x) {
        write_u16(frame);
        write_u16(plane);
        write_u16(y);
        write_u16(x);
        write_u16(events.size());
        for (const auto& event : events)
            stream.write(reinterpret_cast<const char*>(event.data()), event.size());
        if (!stream) throw std::runtime_error("cannot write AV1 coefficient trace");
        events.clear();
    }

    void close() {
        stream.close();
        if (!stream || !events.empty()) throw std::runtime_error("cannot finalize AV1 coefficient trace");
    }
};

#endif
