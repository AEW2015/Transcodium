struct Av1StripeMemory {
    struct Read { unsigned offset, due; };
    static constexpr uint64_t base = 0x1fe000000;
    static constexpr unsigned frame_bytes = 1920 * 1080 * 3 / 2;
    static constexpr unsigned words = frame_bytes / 32;
    const Picture &frame;
    std::deque<Read> pending;
    std::optional<uint64_t> held_ar;
    bool held_r = false;
    unsigned accepted = 0, retired = 0, peak = 0;

    void drive(Vsony_au0_serial_av1_tb &dut, unsigned cycle) {
        dut.av1_arready = cycle % 19 >= 4;
        dut.av1_rvalid = held_r || (!pending.empty() && cycle >= pending.front().due && cycle % 13 >= 3);
        dut.av1_rlast = dut.av1_rvalid;
        dut.av1_rid = 2;
        dut.av1_rresp = 0;
        if (!dut.av1_rvalid) return;
        const auto offset = pending.front().offset;
        for (unsigned word = 0; word < 8; ++word) {
            dut.av1_rdata[word] = 0;
            for (unsigned byte = 0; byte < 4; ++byte)
                dut.av1_rdata[word] |= uint32_t(frame[offset + 4 * word + byte]) << (8 * byte);
        }
    }

    void advance(const Vsony_au0_serial_av1_tb &dut, unsigned cycle) {
        if (held_ar) require(dut.av1_arvalid && *held_ar == dut.av1_araddr, "native AV1 AR moved while stalled");
        held_ar.reset();
        held_r = dut.av1_rvalid && !dut.av1_rready;
        if (dut.av1_rvalid && dut.av1_rready) {
            ++retired;
            pending.pop_front();
        }
        if (!dut.av1_arvalid) return;
        require(dut.av1_arlen == 0 && dut.av1_arid == 2, "a43436 stripe AR convention changed");
        if (!dut.av1_arready) {
            held_ar = dut.av1_araddr;
            return;
        }
        const unsigned stripe = accepted / 5760, line = accepted % 5760, y_words = stripe == 16 ? 3360 : 3840;
        const unsigned offset = line < y_words ? (stripe * 3840 + line) * 32 :
                                2073600 + (stripe * 1920 + line - y_words) * 32;
        require(accepted < words && dut.av1_araddr == base + offset && offset + 32 <= frame_bytes,
                "AV1 DDR read escaped the exact committed NV12 stripe order");
        pending.push_back({offset, cycle + 11 + cycle % 9});
        ++accepted;
        peak = std::max(peak, unsigned(pending.size()));
        require(peak <= 16, "AV1 stripe reader exceeded its outstanding read capacity");
    }
};

void encode_fenced_nv12(Vsony_au0_serial_av1_tb &dut, const Picture &nv12, unsigned start_cycle) {
    require(dut.av1_start && !dut.av1_arvalid && !dut.av1_byte_valid,
            "a43436 AV1 did not start exactly at the committed NV12 fence");
    Av1StripeMemory bus{nv12, {}, {}, false, 0, 0, 0};
    std::vector<uint8_t> packet;
    packet.reserve(131072);
    std::optional<unsigned> held_packet;
    unsigned first_ar = 0, last_r = 0, stripe_retired = 0, last_packet = 0, left = 0, right = 0;
    tick(dut);
    require(!dut.scale_done_valid && !dut.av1_start, "NV12 completion was delivered twice");

    for (unsigned cycle = start_cycle + 1; cycle <= start_cycle + 10'000'000; ++cycle) {
        dut.av1_byte_ready = cycle % 17 != 3;
        bus.drive(dut, cycle);
        dut.eval();
        require(!dut.av1_error && !dut.av1_start && !dut.arvalid && !dut.nv12_valid && !dut.awvalid && !dut.wvalid,
                "AV1 faulted or stale decoder/scaler traffic resumed after the commit");
        if (dut.av1_arvalid && dut.av1_arready && !first_ar) first_ar = cycle;
        if (dut.av1_rvalid && dut.av1_rready) last_r = cycle;
        bus.advance(dut, cycle);
        if (dut.av1_stripe_retire) {
            require(stripe_retired < 17 && dut.av1_stripe_index == stripe_retired &&
                    bus.retired >= std::min((stripe_retired + 1) * 5760, Av1StripeMemory::words),
                    "AV1 stripe retired out of order or before the corresponding DDR returns");
            ++stripe_retired;
        }

        const unsigned offer = (unsigned(dut.av1_byte_last) << 8) | dut.av1_byte;
        if (held_packet) require(dut.av1_byte_valid && offer == *held_packet, "AV1 packet byte changed under backpressure");
        held_packet.reset();
        if (dut.av1_byte_valid && !dut.av1_byte_ready) held_packet = offer;
        if (dut.av1_byte_valid && packet.empty()) {
            left = dut.av1_left_tile_bytes;
            right = dut.av1_right_tile_bytes;
            require(left && right, "AV1 packet offered before both tile sizes were finalized");
        }
        if (dut.av1_byte_valid && dut.av1_byte_ready) {
            require(!last_packet && packet.size() < 131072, "AV1 packet overflow or repeated tail");
            packet.push_back(dut.av1_byte);
            if (dut.av1_byte_last) last_packet = cycle;
        }
        if (dut.av1_done_valid) {
            if (dut.av1_error || dut.start_ready || first_ar <= start_cycle || last_r >= last_packet ||
                last_packet >= cycle || stripe_retired != 17 || bus.accepted != Av1StripeMemory::words ||
                bus.retired != bus.accepted || !bus.pending.empty() || held_packet || !left || !right)
                throw std::runtime_error("incomplete AV1 fence at cycle " + std::to_string(cycle) +
                                         ": reads=" + std::to_string(bus.retired) + "/" + std::to_string(bus.accepted) +
                                         " stripes=" + std::to_string(stripe_retired) + " last_packet=" + std::to_string(last_packet) +
                                         " tile_bytes=" + std::to_string(left) + "/" + std::to_string(right));
            std::ofstream result("sony-au0-live-q116.obu", std::ios::binary);
            result.write(reinterpret_cast<const char *>(packet.data()), packet.size());
            require(bool(result), "could not retain the a43436 AV1 packet");
            for (unsigned hold = 0; hold < 4; ++hold) {
                tick(dut);
                require(dut.av1_done_valid && !dut.av1_error, "held AV1 picture result changed");
            }
            dut.av1_done_ready = 1;
            tick(dut);
            require(!dut.av1_done_valid, "AV1 published a duplicate frame");
            std::cout << "AV1 " << start_cycle << ' ' << first_ar << ' ' << last_r << ' ' << last_packet << ' '
                      << cycle << ' ' << bus.accepted << ' ' << bus.retired << ' ' << bus.peak << ' '
                      << stripe_retired << ' ' << left << ' ' << right << ' ' << packet.size() << std::endl;
            return;
        }
        tick(dut);
    }
    throw std::runtime_error("joined Sony a43436 AV1 timed out after " + std::to_string(stripe_retired) +
                             " stripe retirements and " + std::to_string(bus.retired) + " DDR replies");
}
