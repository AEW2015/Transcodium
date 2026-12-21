struct HdReadModel {
    struct Read { unsigned offset, due; };
    static constexpr uint64_t base = 0x1fe000000;
    static constexpr unsigned pitch = 1920, luma_bytes = pitch * 1080, frame_bytes = luma_bytes * 3 / 2;
    static constexpr unsigned requests = 68 * 60 * 24;
    const Picture &frame;
    std::deque<Read> pending;
    std::optional<uint64_t> held_ar;
    bool held_r = false;
    unsigned accepted = 0, retired = 0, peak = 0;

    void drive(Vsony_au0_serial_hevc_tb &dut, unsigned cycle) {
        dut.hevc_arready = cycle % 19 >= 4;
        dut.hevc_rvalid = held_r || (!pending.empty() && cycle >= pending.front().due && cycle % 13 >= 3);
        dut.hevc_rlast = dut.hevc_rvalid;
        dut.hevc_rresp = 0;
        if (!dut.hevc_rvalid) return;
        const auto offset = pending.front().offset;
        for (unsigned word = 0; word < 8; ++word) {
            dut.hevc_rdata[word] = 0;
            for (unsigned byte = 0; byte < 4; ++byte)
                dut.hevc_rdata[word] |= uint32_t(frame[offset + 4 * word + byte]) << (8 * byte);
        }
    }

    void advance(const Vsony_au0_serial_hevc_tb &dut, unsigned cycle) {
        if (held_ar) require(dut.hevc_arvalid && *held_ar == dut.hevc_araddr, "native PCM AR moved while stalled");
        held_ar.reset();
        held_r = dut.hevc_rvalid && !dut.hevc_rready;
        if (dut.hevc_rvalid && dut.hevc_rready) {
            ++retired;
            pending.pop_front();
        }
        if (!dut.hevc_arvalid) return;
        if (!dut.hevc_arready) {
            held_ar = dut.hevc_araddr;
            return;
        }
        const unsigned band = accepted / (24 * 60), col = accepted / 24 % 60, line = accepted % 24;
        const unsigned offset = (line < 16 ? std::min(16 * band + line, 1079U) * pitch :
                                 luma_bytes + std::min(8 * band + line - 16, 539U) * pitch) + 32 * col;
        require(accepted < requests && dut.hevc_araddr == base + offset && offset + 32 <= frame_bytes,
                "native reader escaped the committed NV12 addresses or padded-row mapping");
        pending.push_back({offset, cycle + 11 + cycle % 9});
        ++accepted;
        peak = std::max(peak, unsigned(pending.size()));
        require(peak <= 8, "PCM reader overran its eight outstanding read credits");
    }
};

void encode_fenced_nv12(Vsony_au0_serial_hevc_tb &dut, const Picture &nv12, unsigned start_cycle) {
    require(dut.hevc_start && !dut.hevc_arvalid && !dut.hevc_bytes_valid,
            "P4 HEVC did not start exactly at the committed NV12 fence");
    HdReadModel bus{nv12, {}, {}, false, 0, 0, 0};
    std::vector<uint8_t> bitstream;
    bitstream.reserve(3'200'000);
    std::optional<uint64_t> held_packet;
    unsigned first_ar = 0, last_r = 0, sample_words = 0, last_sample = 0, last_packet = 0;
    tick(dut);
    require(!dut.scale_done_valid && !dut.hevc_start, "NV12 surface ownership was consumed twice");

    for (unsigned cycle = start_cycle + 1; cycle <= start_cycle + 8'000'000; ++cycle) {
        dut.hevc_bytes_ready = cycle % 17 != 3;
        bus.drive(dut, cycle);
        dut.eval();
        require(!dut.arvalid && !dut.nv12_valid && !dut.awvalid && !dut.wvalid && !dut.hevc_start,
                "a writer or scaler touched memory after passing to the native HEVC reader");
        if (dut.hevc_arvalid && dut.hevc_arready && !first_ar) first_ar = cycle;
        if (dut.hevc_rvalid && dut.hevc_rready) last_r = cycle;
        bus.advance(dut, cycle);
        if (dut.hevc_sample_fire) {
            require(sample_words < pcm_expected::words && dut.hevc_sample_data == pcm_expected::packed_word(nv12, sample_words) &&
                    bool(dut.hevc_sample_last) == (sample_words + 1 == pcm_expected::words),
                    "native PCM reader changed the coded sample order, padding, or end marker");
            ++sample_words;
            last_sample = cycle;
        }

        const uint64_t offer = (uint64_t(dut.hevc_bytes_last) << 35) | (uint64_t(dut.hevc_bytes_count) << 32) | dut.hevc_bytes_data;
        if (held_packet) require(dut.hevc_bytes_valid && offer == *held_packet, "encoded word changed under egress stalls");
        held_packet.reset();
        if (dut.hevc_bytes_valid && !dut.hevc_bytes_ready) held_packet = offer;
        if (dut.hevc_bytes_valid && dut.hevc_bytes_ready) {
            require(dut.hevc_bytes_count >= 1 && dut.hevc_bytes_count <= 4 && !last_packet, "bad PCM HEVC packet word or duplicate tail");
            for (unsigned lane = 0; lane < dut.hevc_bytes_count; ++lane)
                bitstream.push_back(uint8_t(dut.hevc_bytes_data >> (8 * lane)));
            if (dut.hevc_bytes_last) last_packet = cycle;
        }
        if (dut.hevc_done_valid) {
            require(!dut.hevc_done_error && !dut.start_ready && first_ar > start_cycle && last_r < last_sample &&
                    last_sample < last_packet && last_packet < cycle && sample_words == pcm_expected::words &&
                    bus.accepted == HdReadModel::requests && bus.retired == bus.accepted && bus.pending.empty(),
                    "HEVC published before its final read, sample or encoded word");
            std::ofstream result("sony-au0-live-pcm.hevc", std::ios::binary);
            result.write(reinterpret_cast<const char *>(bitstream.data()), bitstream.size());
            require(bool(result), "could not retain the RTL HEVC output");
            for (unsigned hold = 0; hold < 4; ++hold) {
                tick(dut);
                require(dut.hevc_done_valid && !dut.hevc_done_error, "held HEVC completion changed");
            }
            dut.hevc_done_ready = 1;
            tick(dut);
            require(!dut.hevc_done_valid, "HEVC published a duplicate result");
            std::cout << "HEVC " << start_cycle << ' ' << first_ar << ' ' << last_r << ' ' << last_sample << ' '
                      << last_packet << ' ' << cycle << ' ' << bus.accepted << ' ' << bus.retired << ' ' << bus.peak << ' '
                      << sample_words << ' ' << bitstream.size() << std::endl;
            return;
        }
        tick(dut);
    }
    throw std::runtime_error("joined Sony HEVC failed to publish within the bounded NV12 read session");
}
