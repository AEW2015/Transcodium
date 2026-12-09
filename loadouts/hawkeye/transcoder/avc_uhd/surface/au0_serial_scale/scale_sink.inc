void scale_fenced_picture(Vsony_au0_serial_scale_tb &dut, const Picture &retired_ddr, const Picture &stock,
                          unsigned fence_cycle) {
    constexpr unsigned hd_luma = 1920 * 1080;
    constexpr unsigned hd_chroma = hd_luma / 4;
    require(dut.scale_start && !dut.arvalid, "the RTL scaler did not start from exactly the accepted picture fence");
    const auto planar = two_by_two(stock);
    Picture expected(planar.begin(), planar.begin() + hd_luma);
    for (unsigned sample = 0; sample < hd_chroma; ++sample) {
        expected.push_back(planar[hd_luma + sample]);
        expected.push_back(planar[hd_luma + hd_chroma + sample]);
    }
    Picture nv12(hd_bytes);
    std::vector<bool> written(hd_bytes);
    AxiReadModel bus{retired_ddr, true, false, {}, {}, 0, 0, 0};
    std::optional<uint64_t> held;
    unsigned first_ar = 0, last_r = 0, last_output = 0, bytes = 0, placements = 0;

    tick(dut);
    require(!dut.done_valid && !dut.scale_start, "picture fence was consumed more than once by the scaler");
    for (unsigned cycle = fence_cycle + 1; cycle <= fence_cycle + 12'000'000; ++cycle) {
        dut.nv12_ready = cycle % 11 >= 3;
        bus.drive(dut, cycle);
        dut.eval();
        require(!dut.awvalid && !dut.wvalid && !dut.codec_done_accepted && !dut.scale_start,
                "compressed decoder or writer advanced after its consumed fence");

        if (dut.arvalid && dut.arready && !first_ar) first_ar = cycle;
        if (dut.rvalid && dut.rready) last_r = cycle;
        bus.advance(dut, cycle);
        const uint64_t offer = (uint64_t(dut.nv12_address) << 37) | (uint64_t(dut.nv12_strb) << 33) |
                               (uint64_t(dut.nv12_last) << 32) | dut.nv12_data;
        if (held)
            require(dut.nv12_valid && offer == *held, "NV12 address, data or strobe changed while stalled");
        held.reset();
        if (dut.nv12_valid && !dut.nv12_ready) held = offer;
        if (dut.nv12_valid && dut.nv12_ready) {
            const unsigned offset = dut.nv12_address;
            require(offset % 4 == 0 && offset + 4 <= hd_bytes, "RTL NV12 address escaped the HD raster");
            require(offset < hd_luma ? (dut.nv12_strb == 3 || dut.nv12_strb == 12) :
                                      (dut.nv12_strb == 5 || dut.nv12_strb == 10),
                    "NV12 write strobe did not match its luma or chroma position");
            for (unsigned lane = 0; lane < 4; ++lane) {
                if (!(dut.nv12_strb & (1U << lane))) continue;
                const unsigned address = offset + lane;
                const uint8_t actual = dut.nv12_data >> (8 * lane);
                require(!written[address] && expected[address] == actual,
                        "duplicate output position or wrong RTL NV12 sample");
                written[address] = true;
                nv12[address] = actual;
                ++bytes;
            }
            ++placements;
            require(bool(dut.nv12_last) == (bytes == hd_bytes), "NV12 end marker did not close exact raster coverage");
            last_output = cycle;
        }
        if (dut.scale_done_valid) {
            require(!dut.scale_done_error && dut.scale_done_handle == handle && !dut.start_ready && first_ar > fence_cycle &&
                    cycle > last_r && cycle > last_output && bytes == hd_bytes && placements == hd_bytes / 2 &&
                    bus.responses == frame_bytes / 32 && bus.offers == bus.responses / 8 && bus.pending.empty(),
                    "scaler published before every DDR read and NV12 byte retired");
            std::ofstream result("private-1080p.nv12", std::ios::binary);
            result.write(reinterpret_cast<const char *>(nv12.data()), nv12.size());
            require(bool(result), "could not retain the actual RTL NV12 placements");
            for (unsigned stall = 0; stall < 4; ++stall) {
                tick(dut);
                require(dut.scale_done_valid && !dut.scale_done_error && dut.scale_done_handle == handle,
                        "held scaler completion changed");
            }
            dut.scale_done_ready = 1;
            tick(dut);
            require(!dut.scale_done_valid, "scaler published the same result twice");
            std::cout << "SCALE " << fence_cycle << ' ' << first_ar << ' ' << last_r << ' ' << last_output << ' '
                      << cycle << ' ' << bytes << ' ' << placements << ' ' << bus.offers << ' ' << bus.responses << ' '
                      << bus.peak << std::endl;
            return;
        }
        tick(dut);
    }
    throw std::runtime_error("joined Sony scaler failed to publish within the bounded read session");
}
