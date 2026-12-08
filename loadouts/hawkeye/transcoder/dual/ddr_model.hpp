// Fixed time slots reserve alternate 200 MHz memory edges for A and B.
// The granted stream may schedule one 32-byte DDR data beat, read or write.
// There is no borrowing during idle slots or the optional B service stall.
constexpr Time MemoryPeriod = 5000;
constexpr std::size_t ApertureBytes = 0x1000000 + 256;

struct SharedDdr {
    explicit SharedDdr(Time stall_start, Time stall_duration)
        : stall_start(stall_start), stall_end(stall_start + stall_duration) {}

    bool stalled(unsigned stream, Time time) const {
        return stream == 1 && time >= stall_start && time < stall_end;
    }

    bool granted(unsigned stream, Time time) const {
        require((time - InitialMemoryPhase) % MemoryPeriod == 0, "DDR grant requested off the memory edge");
        const auto slot = (time - InitialMemoryPhase) / MemoryPeriod;
        return slot % 2 == stream && !stalled(stream, time);
    }

    void transfer(unsigned stream, Time time) {
        require(granted(stream, time) && last_transfer < time, "Two beats used one shared DDR slot");
        last_transfer = time;
    }

    auto at(unsigned stream, std::uint64_t local_address) {
        require(local_address >= Packet - 64 && local_address - (Packet - 64) < ApertureBytes,
                "Access escaped the per-stream Bank 2B aperture");
        return memory.begin() + stream * ApertureBytes + (local_address - (Packet - 64));
    }

    const Time stall_start, stall_end;

private:
    Time last_transfer = 0;
    std::vector<std::uint8_t> memory = std::vector<std::uint8_t>(2 * ApertureBytes, Guard);
};

struct MemoryStats {
    std::uint64_t grants = 0, requested_without_grant = 0, requested_during_stall = 0;
    std::uint64_t read_write_contention = 0, read_beats = 0, write_beats = 0;
    std::array<Time, 5> max_read_wait{};
    std::array<Time, 6> max_write_wait{};
    std::optional<Time> write_eligible;
    Time accepted_write_wait = 0;
    bool prefer_read = true;
};
