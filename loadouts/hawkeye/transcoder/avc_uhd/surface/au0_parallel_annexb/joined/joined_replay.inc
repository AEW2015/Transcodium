struct SpoolMemory {
    struct Read {
        unsigned address, due;
        bool miss;
    };
    std::vector<uint32_t> words;
    std::array<std::optional<Read>, lane_count> reads{};
    std::array<std::optional<unsigned>, lane_count> cached_line{};
    std::array<unsigned, lane_count> lane_words{}, lane_lines{}, first_read{}, last_read{};
    unsigned next_lane = 0, request_words = 0, retired_words = 0, read_lines = 0, hits = 0;
    unsigned conflicts = 0, stalled_writes = 0, peak_credits = 0;
    bool next_read = true;

    void drive_returns(Vsony_au0_annexb_parallel_tb &dut, unsigned cycle) const {
        dut.spool_response_valid = dut.spool_response_error = 0;
        for (unsigned lane = 0; lane < lane_count; ++lane) {
            if (!reads[lane] || reads[lane]->due > cycle) continue;
            dut.spool_response_valid |= 1U << lane;
            dut.spool_response_data[lane] = words.at(reads[lane]->address);
        }
    }

    void grant(Vsony_au0_annexb_parallel_tb &dut, const WriteModel &pixel, unsigned cycle, bool stalled) {
        dut.spool_read_ready = 0;
        std::optional<unsigned> miss;
        for (unsigned rank = 0; rank < lane_count; ++rank) {
            const unsigned lane = (next_lane + rank) % lane_count;
            const unsigned mask = 1U << lane;
            if (!(dut.spool_read_valid & mask)) continue;
            require(!reads[lane], "lane reused its memory credit early");
            const unsigned line = field(dut.spool_read_addr, lane, 22) / 8;
            if (cached_line[lane] == line) dut.spool_read_ready |= mask;
            else if (!miss) miss = lane;
        }
        if (!miss || (stalled && cycle % 41 < 4)) return;
        const bool ends_pair = (pixel.address || (dut.awready && dut.awvalid)) &&
                               (pixel.payload || (dut.wready && dut.wvalid));
        if (ends_pair) {
            ++conflicts;
            const bool read_wins = next_read;
            next_read = !next_read;
            if (!read_wins) return;
            // Accept at most one physical read or completed 32-byte write in
            // this cycle. One pixel half may still buffer in the controller.
            if (!pixel.payload && dut.wready && dut.wvalid) dut.wready = 0;
            else dut.awready = 0;
            ++stalled_writes;
        }
        dut.spool_read_ready |= 1U << *miss;
        next_lane = (*miss + 1) % lane_count;
    }

    void advance(Vsony_au0_annexb_parallel_tb &dut, unsigned cycle, bool stalled, bool wrote) {
        unsigned miss_count = 0, credits = 0;
        for (unsigned lane = 0; lane < lane_count; ++lane) {
            const unsigned mask = 1U << lane;
            if (dut.spool_response_ready & dut.spool_response_valid & mask) {
                if (reads[lane]->miss) cached_line[lane] = reads[lane]->address / 8;
                reads[lane].reset();
                ++retired_words;
            }
            if (dut.spool_read_ready & dut.spool_read_valid & mask) {
                require(!reads[lane], "overwriting an accepted read");
                const auto address = field(dut.spool_read_addr, lane, 22);
                require(address < words.size(), "read escaped committed compressed spool");
                const bool miss = cached_line[lane] != address / 8;
                reads[lane] = Read{address, cycle + (miss ? (stalled ? 8 + (cycle + lane) % 13 : 3) : 1), miss};
                ++request_words;
                ++lane_words[lane];
                lane_lines[lane] += miss;
                if (!first_read[lane]) first_read[lane] = cycle;
                last_read[lane] = cycle;
                miss_count += miss;
                hits += !miss;
            }
            credits += reads[lane].has_value();
        }
        require(miss_count + unsigned(wrote) <= 1, "issued two commands on the shared physical channel");
        read_lines += miss_count;
        peak_credits = std::max(peak_credits, credits);
    }
};

void verify_pps(const Vsony_au0_annexb_parallel_tb &dut, const Source &source) {
    require(dut.cb_offset == (source.cb_offset & 127) && dut.cr_offset == (source.cr_offset & 127),
            "live PPS chroma offsets differ");
    for (unsigned i = 0; i < 4; ++i)
        require(source.i16_weights[i] == dut.i16_weights[i] && source.cb_weights[i] == dut.cb_weights[i] &&
                source.cr_weights[i] == dut.cr_weights[i], "live 4x4 PPS differs");
    for (unsigned i = 0; i < 16; ++i)
        require(source.i8_weights[i] == dut.i8_weights[i], "live 8x8 PPS differs");
}

void replay(const std::array<Source, lane_count> &sources, const Picture &stock, const char *output,
            bool stalled, const char *raw_path) {
    std::ifstream original(raw_path, std::ios::binary);
    const std::vector<uint8_t> raw{std::istreambuf_iterator<char>(original), {}};
    require(raw.size() == 2227972, "expected unchanged original Annex B AU0");
    Vsony_au0_annexb_parallel_tb dut;
    dut.clk = 0;
    dut.rst = 1;
    dut.load_valid = dut.byte_valid = dut.byte_last = dut.memory_idle = dut.reject_ready = dut.done_ready = 0;
    dut.spool_write_ready = dut.spool_write_drained = dut.spool_write_error = 0;
    dut.spool_read_ready = dut.spool_response_valid = dut.spool_response_error = 0;
    dut.lane_admit_enable = dut.accept_coefficients = dut.pixel_output_enable = dut.awready = dut.wready = dut.bvalid = 0;
    dut.current_epoch = picture_epoch;
    dut.surface_base = base;
    dut.surface_handle = handle;
    dut.eval();
    tick(dut);
    dut.rst = 0;
    dut.memory_idle = 1;
    dut.load_valid = 1;
    dut.eval();
    require(dut.load_ready && !dut.start_valid && !dut.busy, "missing empty admitted-picture slot");
    tick(dut);
    dut.load_valid = 0;

    WriteModel pixels(stock, stalled, false);
    SpoolMemory spool;
    std::array<SliceState, lane_count> runs{};
    std::array<unsigned, lane_count> first_i420{}, last_i420{}, last_b_by_lane{};
    unsigned source_byte = 0, raw_lines = 0, spool_write_lines = 0;
    unsigned cached_raw_line = std::numeric_limits<unsigned>::max();
    unsigned last_input = 0, last_write = 0, first_fenced = 0, last_lane_record = 0, all_lanes_fed = 0;
    unsigned last_b = 0, peak_live = 0, completed = 0;
    bool source_held = false;
    for (unsigned cycle = 1; cycle <= 25'000'000; ++cycle) {
        bool raw_command = false;
        if (source_byte < raw.size() && source_byte / 32 != cached_raw_line) {
            cached_raw_line = source_byte / 32;
            ++raw_lines;
            raw_command = true;
        }
        source_held = source_held || (source_byte < raw.size() && (!stalled || cycle % 61 != 17));
        dut.byte_valid = source_held;
        dut.byte_last = source_held && source_byte + 1 == raw.size();
        dut.byte_data = source_byte < raw.size() ? raw[source_byte] : 0;
        dut.spool_write_ready = (!stalled || cycle % 23 < 20) &&
                                (!raw_command || spool.words.size() % 8 != 7);
        dut.spool_write_drained = last_input && cycle >= last_input + 23 && cycle >= last_write + 19;
        dut.lane_admit_enable = dut.accept_coefficients = dut.pixel_output_enable = 0;
        for (unsigned lane = 0; lane < lane_count; ++lane) {
            const unsigned mask = 1U << lane;
            const auto &run = runs[lane];
            const unsigned start_gap = !stalled ? 1 : (lane == lane_count - 1 ? 32 : 1 + lane % 3);
            if (first_fenced && cycle >= first_fenced + start_gap) dut.lane_admit_enable |= mask;
            if (!run.start || run.done) continue;
            if (!stalled || (cycle - run.start - 1 + lane) % 4 == 3) dut.accept_coefficients |= mask;
            if (!stalled || (cycle - run.start - 1 + 3 * lane) % 4 == 0) dut.pixel_output_enable |= mask;
        }
        dut.spool_read_ready = 0;
        spool.drive_returns(dut, cycle);
        pixels.drive(dut, cycle);
        dut.eval();
        if (first_fenced) spool.grant(dut, pixels, cycle, stalled);
        dut.eval();
        require(!dut.rejection && !dut.protocol_fault && !dut.done_error,
                "live Annex B rejected or faulted during original picture");
        if (dut.byte_valid && dut.byte_ready) {
            source_held = false;
            if (++source_byte == raw.size()) last_input = cycle;
        }
        if (dut.spool_write_valid && dut.spool_write_ready) {
            require(!first_fenced && dut.spool_write_addr == spool.words.size(), "live spool write crossed descriptor fence");
            spool.words.push_back(dut.spool_write_data);
            last_write = cycle;
            if (spool.words.size() % 8 == 0) ++spool_write_lines;
        }
        if (dut.start_valid && dut.start_ready) {
            require(!first_fenced && source_byte == raw.size() && dut.spool_write_drained &&
                    spool.words.size() == 742475, "picture leased before exact committed spool");
            verify_pps(dut, sources[0]);
            first_fenced = cycle;
            spool_write_lines += spool.words.size() % 8 != 0;
        }
        unsigned live = 0;
        for (unsigned lane = 0; lane < lane_count; ++lane) {
            observe_lane(dut, sources[lane], runs[lane], lane, cycle);
            live += runs[lane].start != 0 && runs[lane].done == 0;
        }
        peak_live = std::max(peak_live, live);
        completed |= dut.slice_data_valid & dut.slice_data_ready & dut.slice_data_last;
        if (!last_lane_record && completed == all_lanes) last_lane_record = cycle;
        if (!all_lanes_fed && dut.distribution_done) all_lanes_fed = cycle;
        if (dut.bvalid && dut.bready)
            last_b_by_lane[dut.bid & 7] = last_b = cycle;
        const unsigned pairs_before = pixels.total_pairs;
        const auto per_lane_before = pixels.writes;
        pixels.advance(dut, cycle);
        if (pixels.total_pairs != pairs_before) {
            for (unsigned lane = 0; lane < lane_count; ++lane) {
                if (per_lane_before[lane] == pixels.writes[lane]) continue;
                if (!first_i420[lane]) first_i420[lane] = cycle;
                last_i420[lane] = cycle;
            }
        }
        spool.advance(dut, cycle, stalled, pixels.total_pairs != pairs_before);
        if (dut.done_valid) {
            unsigned sent = 0, macroblocks = 0, last_codec = 0;
            for (unsigned lane = 0; lane < lane_count; ++lane) {
                const auto &slice = runs[lane];
                require(slice.done && pixels.writes[lane] == rows[lane] * beats_per_band &&
                        pixels.retired[lane] == pixels.writes[lane], "missing positive terminal or lane B response");
                sent += slice.sent;
                macroblocks += slice.output_mb;
                last_codec = std::max(last_codec, slice.done);
            }
            require(first_fenced && last_lane_record && all_lanes_fed == last_lane_record + 1 &&
                    spool.request_words == spool.words.size() && spool.retired_words == spool.request_words &&
                    dut.retired_slices == all_lanes && dut.done_epoch == picture_epoch && dut.done_base == base &&
                    dut.done_handle == handle && peak_live == lane_count && macroblocks == 32400 &&
                    pixels.total_pairs == total_writes && cycle > std::max(last_codec, last_b) &&
                    pixels.pending == 0 && !pixels.address && !pixels.payload && !pixels.held_address &&
                    !pixels.held_payload && pixels.received == stock && spool.conflicts > 0,
                    "picture publication did not match full stock I420 or shared arbitration");
            std::ofstream result(output, std::ios::binary);
            result.write(reinterpret_cast<const char *>(pixels.received.data()), pixels.received.size());
            require(bool(result), "could not save verified DDR raster");
            dut.done_ready = 1;
            tick(dut);
            require(!dut.done_valid && !dut.busy, "picture result repeated");
            tick(dut);
            require(dut.load_ready && !dut.start_valid && !dut.spool_read_valid && !dut.spool_write_valid,
                    "spool failed to retire after accepted picture");
            std::cout << "PICTURE " << cycle << ' ' << sent << ' ' << macroblocks << ' ' << frame_bytes << ' '
                      << pixels.total_pairs << ' ' << pixels.peak << ' ' << pixels.reordered << ' ' << last_b << ' '
                      << last_codec << ' ' << peak_live << '\n';
            std::cout << "ADMISSION " << last_input << ' ' << last_write << ' ' << first_fenced << ' '
                      << last_lane_record << ' ' << all_lanes_fed << ' ' << raw_lines << ' ' << spool_write_lines << '\n';
            std::cout << "SHARED " << spool.request_words << ' ' << spool.retired_words << ' ' << spool.read_lines << ' '
                      << spool.hits << ' ' << spool.conflicts << ' ' << spool.stalled_writes << ' ' << spool.peak_credits << '\n';
            for (unsigned lane = 0; lane < lane_count; ++lane)
                std::cout << "MEMLANE " << lane << ' ' << spool.lane_words[lane] << ' ' << spool.lane_lines[lane] << ' '
                          << spool.first_read[lane] << ' ' << spool.last_read[lane] << ' ' << first_i420[lane] << ' '
                          << last_i420[lane] << ' ' << last_b_by_lane[lane] << '\n';
            return;
        }
        tick(dut);
    }
    throw std::runtime_error("live Annex B picture did not reach its final shared DDR fence");
}
