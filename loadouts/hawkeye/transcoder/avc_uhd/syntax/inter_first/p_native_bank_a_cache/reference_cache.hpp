#pragma once

#include <algorithm>
#include <array>
#include <cstdint>
#include <vector>

using ReferenceBeat = std::array<uint8_t, 32>;

class ReferenceCache {
    struct Line {
        unsigned offset = 0;
        bool valid = false;
        ReferenceBeat bytes{};
    };

    const std::vector<uint8_t>* surface = nullptr;
    std::vector<Line> lines;

    unsigned index(unsigned offset) const {
        const unsigned beat = offset / ReferenceBeat{}.size();
        return (beat ^ (beat >> 7)) & (lines.size() - 1);
    }

public:
    void attach(unsigned count, const std::vector<uint8_t>& reference) {
        surface = &reference;
        lines.resize(count);
    }

    const ReferenceBeat* lookup(unsigned offset) const {
        if (lines.empty()) return nullptr;
        const auto& line = lines[index(offset)];
        return line.valid && line.offset == offset ? &line.bytes : nullptr;
    }

    void fill(unsigned offset) {
        if (lines.empty()) return;
        auto& line = lines[index(offset)];
        line.offset = offset;
        line.valid = true;
        std::copy_n(surface->begin() + offset, line.bytes.size(), line.bytes.begin());
    }

    bool exact(unsigned offset, const ReferenceBeat& response) const {
        return std::equal(response.begin(), response.end(), surface->begin() + offset);
    }
};
