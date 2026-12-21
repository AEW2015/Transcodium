void observe_pps(const Vsony_au0_serial_picture_tb &dut) {
    if (dut.pps_weight_valid)
        std::cout << "WEIGHT " << unsigned(dut.observed_pps) << ' ' << unsigned(dut.pps_weight_list) << ' '
                  << unsigned(dut.pps_weight_index) << ' ' << unsigned(dut.pps_weight_value) << '\n';
    if (dut.pps_loaded)
        std::cout << "PPS " << unsigned(dut.observed_pps) << ' ' << unsigned(dut.pps_load_error) << ' '
                  << unsigned(dut.pps_cb_offset) << ' ' << unsigned(dut.pps_cr_offset) << ' '
                  << unsigned(dut.pps_scaling_start) << ' ' << unsigned(dut.pps_scaling_end) << '\n';
}

void check_pixels(const Vsony_au0_serial_picture_tb &dut, const Source &source, unsigned mb,
                  std::array<bool, 384> &covered, unsigned &count) {
    require(mb < source.macroblocks.size() && !dut.pixels_error && dut.pixels_address == source.first_mb + mb &&
            dut.pixels_plane < 3, "live pixel escaped its native macroblock");
    const auto &expected = source.macroblocks[mb];
    require(dut.pixels_size8 == (!dut.pixels_plane && expected.size8), "unexpected live transform size");
    const unsigned side = dut.pixels_size8 ? 8 : 4;
    const unsigned stride = dut.pixels_plane ? 8 : 16;
    const unsigned base = dut.pixels_plane ? 256 + (dut.pixels_plane - 1) * 64 : 0;
    require(dut.pixels_x + side <= stride && dut.pixels_y + side <= stride, "live block escaped its plane");
    for (unsigned y = 0; y < side; ++y)
        for (unsigned x = 0; x < side; ++x) {
            const unsigned byte = y * side + x;
            const unsigned position = base + (dut.pixels_y + y) * stride + dut.pixels_x + x;
            const unsigned observed = (dut.pixels[byte / 4] >> (8 * (byte & 3))) & 255;
            if (covered[position] || observed != expected.pixels[position])
                throw std::runtime_error("duplicate or incorrect live sample at MB " + std::to_string(source.first_mb + mb) +
                                         " plane " + std::to_string(dut.pixels_plane) + " sample " + std::to_string(position));
            covered[position] = true;
            ++count;
        }
}

void replay(const std::vector<Source> &sources, const std::vector<uint8_t> &annexb, const Picture &stock,
            const char *output, unsigned gap) {
    constexpr unsigned epoch = 0x2e;
    Vsony_au0_serial_picture_tb dut;
    dut.clk = 0;
    dut.rst = 1;
    dut.start_valid = dut.byte_valid = dut.byte_last = dut.accept_coefficients = dut.pixel_output_enable = 0;
    dut.awready = dut.wready = dut.bvalid = dut.done_ready = 0;
    dut.eval();
    tick(dut);
    tick(dut);
    dut.rst = 0;
    dut.memory_idle = dut.start_valid = 1;
    dut.surface_base = base;
    dut.surface_handle = handle;
    dut.current_epoch = epoch;
    dut.eval();
    require(dut.start_ready && !dut.done_valid, "could not begin a clean native picture lease");
    tick(dut);
    dut.start_valid = dut.memory_idle = 0;

    WriteModel memory(stock, true, false);
    std::array<bool, 384> covered{};
    unsigned sent = 0, completed = 0, accumulated_mbs = 0, wrote_samples = 0, last_b = 0, last_codec = 0;
    unsigned retired = 0, output_mb = 0, covered_bytes = 0, bits = 0, previous_bits = 0, header_cycle = 0;
    bool offered = false, active = false, seeded = false;
    for (unsigned cycle = 1; cycle <= 180'000'000; ++cycle) {
        if (!offered && sent < annexb.size() && cycle % (gap + 1) == 0) {
            offered = true;
            dut.byte_data = annexb[sent];
            dut.byte_last = sent + 1 == annexb.size();
        }
        dut.byte_valid = offered;
        dut.accept_coefficients = cycle % (gap + 1) == gap;
        dut.pixel_output_enable = cycle % (gap + 1) == 0;
        memory.drive(dut, cycle);
        dut.eval();
        observe_pps(dut);
        if (dut.ingress_error || dut.codec_error || dut.protocol_fault)
            throw std::runtime_error("ingress, codec or DDR fault at slice " + std::to_string(dut.slice_index) +
                                     " byte " + std::to_string(sent) + " cycle " + std::to_string(cycle) +
                                     " ingress=" + std::to_string(dut.ingress_error) +
                                     " codec=" + std::to_string(dut.codec_error) +
                                     " ddr=" + std::to_string(dut.protocol_fault));
        require(dut.slice_index == completed, "serial decoder changed writer ownership without one accepted terminal");
        if (dut.byte_valid && dut.byte_ready) {
            ++sent;
            offered = false;
        }
        if (dut.header_accepted) {
            require(!active && completed < sources.size(), "unexpected extra or early source slice header");
            const auto &source = sources[completed];
            require(dut.header_first_mb == source.first_mb && dut.header_qp == source.slice_qp &&
                    dut.header_cabac_start == source.start && dut.header_pps_id == 3,
                    "live original slice header differs from the checked ingress");
            active = true;
            seeded = false;
            retired = output_mb = covered_bytes = previous_bits = bits = 0;
            covered.fill(false);
            header_cycle = cycle;
            std::cout << "HEADER " << completed << ' ' << source.first_mb << ' ' << unsigned(dut.header_pps_id)
                      << ' ' << unsigned(dut.header_qp) << ' ' << unsigned(dut.header_cabac_start) << ' ' << cycle << std::endl;
        } else if (active) {
            const auto &source = sources[completed];
            const unsigned delta = (dut.bits_read - previous_bits) & 65535;
            require(delta <= 1, "CABAC bit position skipped or reset within a live slice");
            bits += delta;
            previous_bits = dut.bits_read;
            if (!seeded && bits == 9) {
                require(dut.cod_range == 510 && dut.cod_offset == source.initial_offset, "live CABAC reseed differs");
                seeded = true;
            }
            if (dut.mb_terminate_valid) {
                require(seeded && retired < source.macroblocks.size() &&
                        dut.mb_terminate_end == (retired + 1 == source.macroblocks.size()), "wrong live terminate bin");
                const auto &expected = source.macroblocks[retired++];
                if (bits != expected.bits || dut.cod_range != expected.range || dut.cod_offset != expected.offset)
                    throw std::runtime_error("live arithmetic state differs at MB " + std::to_string(source.first_mb + retired - 1));
            }
            if (dut.pixels_valid && dut.pixels_ready) {
                check_pixels(dut, source, output_mb, covered, covered_bytes);
                if (dut.pixels_last) {
                    require(covered_bytes == 384, "native writer accepted an incomplete macroblock");
                    ++output_mb;
                    wrote_samples += covered_bytes;
                    covered_bytes = 0;
                    covered.fill(false);
                }
            }
            if (dut.codec_done_accepted) {
                require(dut.end_of_slice && output_mb == source.macroblocks.size() && retired == output_mb,
                        "live codec terminal did not close the complete original slice");
                accumulated_mbs += output_mb;
                std::cout << "SLICE " << completed << ' ' << source.first_mb << ' ' << source.first_mb + output_mb - 1
                          << ' ' << output_mb << ' ' << bits << ' ' << unsigned(dut.cod_range) << ' ' << unsigned(dut.cod_offset)
                          << ' ' << header_cycle << ' ' << cycle << std::endl;
                ++completed;
                active = false;
                last_codec = cycle;
            }
        } else require(!dut.pixels_valid && !dut.mb_terminate_valid && !dut.codec_done_accepted,
                       "decoder supplied a live result without an admitted original header");

        if (dut.bvalid && dut.bready) last_b = cycle;
        memory.advance(dut, cycle);
        if (dut.done_valid) {
            require(!dut.done_error && dut.retired_slices == 255 && dut.done_epoch == epoch && dut.done_handle == handle &&
                    dut.done_base == base && completed == 8 && accumulated_mbs == 32400 && wrote_samples == frame_bytes &&
                    sent == annexb.size() && cycle > last_codec && cycle > last_b && memory.total_pairs == total_writes,
                    "frame publication did not follow all original terminals and DDR writes");
            require(!memory.pending && !memory.address && !memory.payload && !memory.held_address && !memory.held_payload,
                    "frame published with outstanding Bank A writes");
            for (unsigned lane = 0; lane < 8; ++lane)
                require(memory.writes[lane] == rows[lane] * beats_per_band && memory.retired[lane] == memory.writes[lane],
                        "frame publication missed a writer band or response");
            std::ofstream result(output, std::ios::binary);
            result.write(reinterpret_cast<const char *>(memory.received.data()), memory.received.size());
            require(bool(result), "could not save the actual accepted DDR writes");
            for (unsigned hold = 0; hold < 4; ++hold) {
                tick(dut);
                require(dut.done_valid && !dut.done_error && !dut.start_ready, "held surface publication changed");
            }
            dut.done_ready = 1;
            tick(dut);
            require(!dut.done_valid && !dut.busy, "live surface publication repeated");
            std::cout << "PICTURE " << cycle << ' ' << sent << ' ' << completed << ' ' << accumulated_mbs << ' '
                      << wrote_samples << ' ' << memory.total_pairs << ' ' << memory.peak << ' ' << last_b << ' '
                      << last_codec << std::endl;
            return;
        }
        tick(dut);
    }
    throw std::runtime_error("serial AU0 timeout with " + std::to_string(completed) + " complete slices and " +
                             std::to_string(sent) + " accepted bytes");
}
}

int main(int argc, char **argv) try {
    require(argc == 6, "usage: SERIAL_AU0 VECTORS ANNEXB STOCK_I420 OUTPUT_I420 GAP");
    std::ifstream vectors(argv[1]);
    std::vector<Source> slices(8);
    for (auto &slice : slices)
        require(read(vectors, slice), "missing sealed original slice vectors");
    Source extra;
    require(!read(vectors, extra) && vectors.eof(), "extra source vector outside original access unit");
    std::ifstream file(argv[2], std::ios::binary);
    require(bool(file), "could not open original Sony Annex B access unit");
    const std::vector<uint8_t> annexb((std::istreambuf_iterator<char>(file)), std::istreambuf_iterator<char>());
    replay(slices, annexb, read_picture(argv[3]), argv[4], std::stoul(argv[5]));
    return 0;
} catch (const std::exception &problem) {
    std::cerr << problem.what() << '\n';
    return 1;
}
