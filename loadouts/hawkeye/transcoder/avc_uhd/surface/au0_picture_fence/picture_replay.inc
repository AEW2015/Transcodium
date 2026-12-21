struct Block {
    unsigned mb, plane, x, y, side;
    bool last;
};

using SliceBlocks = std::array<std::vector<Block>, 8>;

SliceBlocks read_modes(const char *path) {
    std::ifstream modes(path);
    SliceBlocks result;
    for (unsigned lane = 0; lane < 8; ++lane) {
        auto &blocks = result[lane];
        for (unsigned mb = first[lane] * mb_columns; mb < (first[lane] + rows[lane]) * mb_columns; ++mb) {
            unsigned i8;
            require(bool(modes >> i8) && i8 <= 1, "missing native AU0 transform mode");
            for (unsigned chunk = 0; chunk < (i8 ? 4 : 16); ++chunk) {
                const unsigned x = i8 ? (chunk & 1) * 8 : (((chunk & 4) >> 1) | (chunk & 1)) * 4;
                const unsigned y = i8 ? (chunk >> 1) * 8 : (((chunk & 8) >> 2) | ((chunk & 2) >> 1)) * 4;
                blocks.push_back({mb, 0, x, y, i8 ? 8U : 4U, false});
            }
            for (unsigned plane = 1; plane <= 2; ++plane)
                for (unsigned chunk = 0; chunk < 4; ++chunk)
                    blocks.push_back({mb, plane, (chunk & 1) * 4, (chunk >> 1) * 4, 4, plane == 2 && chunk == 3});
        }
    }
    unsigned extra;
    require(!(modes >> extra) && modes.eof(), "extra transform modes outside native AU0");
    return result;
}

void offer(Vavc_uhd_au0_picture_surface &dut, const Picture &picture, unsigned lane, const Block &block) {
    const unsigned mb_word = lane / 2, mb_shift = 16 * (lane % 2);
    dut.pixels_address[mb_word] &= ~(0xffffU << mb_shift);
    dut.pixels_address[mb_word] |= block.mb << mb_shift;
    dut.pixels_plane |= block.plane << (2 * lane);
    dut.pixels_x |= block.x << (4 * lane);
    dut.pixels_y |= block.y << (4 * lane);
    if (block.side == 8) dut.pixels_size8 |= 1U << lane;
    if (block.last) dut.pixels_last |= 1U << lane;
    const unsigned stride = block.plane ? width / 2 : width;
    const unsigned start = block.plane ? y_bytes + (block.plane - 1) * (y_bytes / 4) : 0;
    const unsigned mb_side = block.plane ? 8 : 16;
    const unsigned x = (block.mb % mb_columns) * mb_side + block.x;
    const unsigned y = (block.mb / mb_columns) * mb_side + block.y;
    for (unsigned word = 0; word < 16; ++word) dut.pixels[16 * lane + word] = 0;
    for (unsigned row = 0; row < block.side; ++row)
        for (unsigned col = 0; col < block.side; ++col) {
            const unsigned offset = row * block.side + col;
            const auto value = picture[start + (y + row) * stride + x + col];
            dut.pixels[16 * lane + offset / 4] |= uint32_t(value) << (8 * (offset % 4));
        }
}

void put_boundaries(Vavc_uhd_au0_picture_surface &dut, bool wrong_last) {
    for (unsigned word = 0; word < 4; ++word) {
        const unsigned lane = 2 * word;
        const auto start = [lane](unsigned relative) { return first[lane + relative] * mb_columns; };
        const auto last = [lane](unsigned relative) { return (first[lane + relative] + rows[lane + relative]) * mb_columns - 1; };
        dut.decoder_first_mb[word] = start(0) | (start(1) << 16);
        dut.decoder_last_mb[word] = last(0) | ((wrong_last && word == 3 ? last(0) : last(1)) << 16);
    }
}

void reset(Vavc_uhd_au0_picture_surface &dut) {
    dut.reset = 1;
    dut.memory_idle = dut.start_valid = dut.pixels_valid = dut.decoder_done_valid = dut.bvalid = 0;
    dut.awready = dut.wready = dut.done_ready = 0;
    dut.eval();
    require(!dut.done_valid && !dut.start_ready && !dut.awvalid && !dut.wvalid && !dut.bready,
            "reset exposed a stale write, response, or new frame lease");
    tick(dut);
    dut.reset = 0;
    dut.eval();
    require(!dut.busy && !dut.done_valid && dut.retired_slices == 0 && !dut.start_ready && !dut.protocol_fault,
            "reset left an old result or granted without a quiescent write port");
}

void begin_picture(Vavc_uhd_au0_picture_surface &dut, unsigned epoch) {
    dut.start_valid = dut.memory_idle = 1;
    dut.surface_base = base;
    dut.surface_handle = handle;
    dut.current_epoch = epoch;
    dut.pixels_valid = dut.pixels_error = dut.decoder_done_valid = dut.decoder_done_error = 0;
    dut.bvalid = dut.done_ready = 0;
    for (unsigned lane = 0; lane < 8; ++lane) dut.decoder_epoch[lane] = epoch;
    dut.eval();
    require(dut.start_ready && !dut.done_valid, "dirty or stale picture lease before new start");
    tick(dut);
    dut.start_valid = dut.memory_idle = 0;
    dut.eval();
    require(dut.busy && !dut.start_ready && dut.retired_slices == 0, "the start did not allocate eight writers together");
}

void reset_with_pending_b(Vavc_uhd_au0_picture_surface &dut, const Picture &native, const Picture &stock,
                          const SliceBlocks &blocks) {
    begin_picture(dut, 0x40);
    WriteModel memory(stock, false, false);
    unsigned issued = 0;
    for (unsigned cycle = 0; cycle < 100000; ++cycle) {
        dut.pixels_valid = 1;
        dut.pixels_plane = dut.pixels_x = dut.pixels_y = dut.pixels_size8 = dut.pixels_last = 0;
        offer(dut, native, 0, blocks[0][issued]);
        memory.drive(dut, cycle);
        dut.bvalid = 0;
        dut.eval();
        if (dut.pixels_ready & 1) ++issued;
        memory.advance(dut, cycle);
        tick(dut);
        if (memory.pending) {
            require(memory.total_pairs == 1 && !dut.done_valid, "reset fixture did not hold the first accepted write");
            reset(dut);
            return;
        }
    }
    throw std::runtime_error("reset fixture did not acquire a real outstanding B");
}

enum class Scenario {ready, stalled, wrong_boundary, no_positive_end, ddr_error, stale_b, invalidate};

void replay(Vavc_uhd_au0_picture_surface &dut, const Picture &native, const Picture &stock,
            const SliceBlocks &blocks, unsigned epoch, Scenario scenario, const char *label) {
    const bool stalled = scenario != Scenario::ready;
    const bool ddr_error = scenario == Scenario::ddr_error;
    const bool stale_b = scenario == Scenario::stale_b;
    const bool wrong_boundary = scenario == Scenario::wrong_boundary;
    const bool no_positive_end = scenario == Scenario::no_positive_end;
    const bool invalidate = scenario == Scenario::invalidate;
    const bool failure = ddr_error || stale_b || wrong_boundary || no_positive_end;
    begin_picture(dut, epoch);
    put_boundaries(dut, wrong_boundary);

    // Inject an old decoder terminal and a bad pixel block before this
    // generation produces anything. Neither can complete nor poison a lane.
    dut.decoder_epoch[0] = epoch - 1;
    dut.decoder_done_valid = dut.decoder_positive_end = dut.pixels_valid = dut.pixels_error = 1;
    dut.eval();
    require((dut.decoder_done_ready & dut.pixels_ready & 1) && !dut.done_valid, "stale decoder input could not drain");
    tick(dut);
    dut.decoder_epoch[0] = epoch;
    dut.pixels_error = 0;

    WriteModel memory(stock, stalled, ddr_error);
    std::array<unsigned, 8> issued{};
    unsigned held = 0, terminals = 0, last_terminal = 0, last_response = 0;
    unsigned final_b_holds = 0, late_status_wait = 0;
    bool injected_stale = false;
    for (unsigned cycle = 0; cycle < 8000000; ++cycle) {
        dut.pixels_valid = dut.pixels_plane = dut.pixels_x = dut.pixels_y = dut.pixels_size8 = dut.pixels_last = 0;
        dut.decoder_done_valid = 0;
        dut.decoder_positive_end = no_positive_end ? 0x7f : 0xff;
        for (unsigned lane = 0; lane < 8; ++lane) {
            const unsigned mask = 1U << lane;
            if (issued[lane] < blocks[lane].size()) {
                if (!stalled || (held & mask) || (cycle + lane * 3) % 11 >= 3) {
                    dut.pixels_valid |= mask;
                    offer(dut, native, lane, blocks[lane][issued[lane]]);
                }
            } else if (!(terminals & mask) && (!stalled || lane != 7 || late_status_wait >= 37)) {
                dut.decoder_done_valid |= mask;
            }
        }
        if (stalled && !ddr_error && memory.total_pairs == total_writes && memory.pending == 0)
            ++late_status_wait;
        // The error lane may stop writes early, so keep the last healthy
        // lane's status independent once its final write has drained.
        if (ddr_error && memory.retired[7] == rows[7] * beats_per_band) ++late_status_wait;

        memory.drive(dut, cycle);
        if (stalled && !ddr_error && memory.total_pairs == total_writes && memory.pending == 1 && final_b_holds < 41) {
            dut.bvalid = 0;
            ++final_b_holds;
        }
        if (stale_b && !injected_stale && memory.pending) {
            unsigned pending_lane = 0;
            while (memory.replies[pending_lane].empty()) ++pending_lane;
            dut.bvalid = 1;
            dut.bid = ((epoch - 1) & 15) * 8 + pending_lane;
            dut.bresp = 0;
            injected_stale = true;
        }
        dut.eval();
        const bool expected_b = dut.bvalid && (dut.bid >> 3) == (epoch & 15);
        if (expected_b) last_response = cycle;
        held = dut.pixels_valid & ~dut.pixels_ready;
        for (unsigned lane = 0; lane < 8; ++lane)
            if (((dut.pixels_valid & dut.pixels_ready) >> lane) & 1) ++issued[lane];
        if (dut.decoder_done_valid & dut.decoder_done_ready) last_terminal = cycle;
        terminals |= dut.decoder_done_valid & dut.decoder_done_ready;
        memory.advance(dut, cycle);
        if (!injected_stale) require(!dut.protocol_fault, "valid generation raised a shared response fault");
        if (!dut.done_valid) {
            tick(dut);
            continue;
        }

        require(dut.retired_slices == 0xff && terminals == 0xff && !dut.start_ready &&
                dut.done_error == failure && dut.protocol_fault == stale_b && cycle > last_response && cycle > last_terminal,
                "picture result escaped one of the slice, terminal, response, or fault fences");
        require(!memory.pending && !memory.address && !memory.payload && !memory.held_address && !memory.held_payload,
                "picture result escaped accepted DDR traffic");
        for (unsigned lane = 0; lane < 8; ++lane) {
            require(issued[lane] == blocks[lane].size() && memory.writes[lane] == memory.retired[lane],
                    "writer accepted a partial raster or left behind B responses");
            if (ddr_error && lane == 3)
                require(memory.writes[lane] > 0 && memory.writes[lane] <= 8, "faulted writer exceeded its first eight credits");
            else require(memory.writes[lane] == rows[lane] * beats_per_band, "healthy writer did not cover its original band");
        }
        if (stalled && !ddr_error)
            require(final_b_holds == 41 && last_terminal >= last_response + 37, "final DDR B and positive term were not independently delayed");
        dut.pixels_valid = dut.decoder_done_valid = dut.bvalid = 0;
        for (unsigned hold = 0; hold < 4; ++hold) {
            require(dut.done_valid && dut.done_error == failure && dut.done_epoch == epoch &&
                    dut.done_base == base && dut.done_handle == handle, "publication changed while held by the consumer");
            tick(dut);
        }

        if (invalidate) {
            dut.current_epoch = epoch + 1;
            dut.eval();
            require(!dut.done_valid, "old generation remained consumable on epoch change");
            tick(dut);
            dut.current_epoch = epoch;
            dut.eval();
            require(!dut.done_valid, "old generation resurrected after epoch returned");
        } else {
            dut.done_ready = 1;
            tick(dut);
        }
        require(!dut.busy && !dut.done_valid, "completed frame was offered twice");
        std::cout << label << ' ' << cycle + 1 << ' ' << memory.total_pairs << ' ' << memory.peak << ' '
                  << memory.reordered << ' ' << memory.writes[3] << ' ' << last_response + 1 << ' ' << last_terminal + 1
                  << ' ' << unsigned(dut.done_error) << '\n';
        return;
    }
    throw std::runtime_error("Sony AU0 publication did not drain within the bounded model run");
}
}

int main(int argc, char **argv) try {
    require(argc == 4, "usage: AU0_PICTURE_SURFACE NATIVE_I420 STOCK_I420 TRANSFORM_MODES");
    const auto native = read_picture(argv[1]);
    const auto stock = read_picture(argv[2]);
    const auto blocks = read_modes(argv[3]);
    Vavc_uhd_au0_picture_surface dut;
    dut.clk = 0;
    reset(dut);
    reset_with_pending_b(dut, native, stock, blocks);
    replay(dut, native, stock, blocks, 0x41, Scenario::ready, "ready-after-reset");
    replay(dut, native, stock, blocks, 0x42, Scenario::stalled, "stalled");
    replay(dut, native, stock, blocks, 0x43, Scenario::wrong_boundary, "duplicate-terminal-band");
    replay(dut, native, stock, blocks, 0x49, Scenario::no_positive_end, "missing-positive-terminate");
    replay(dut, native, stock, blocks, 0x44, Scenario::ddr_error, "ddr-error");
    replay(dut, native, stock, blocks, 0x45, Scenario::invalidate, "epoch-invalidates-held-result");
    replay(dut, native, stock, blocks, 0x46, Scenario::stale_b, "stale-ddr-epoch");
    reset(dut);
    replay(dut, native, stock, blocks, 0x47, Scenario::ready, "ready-after-quarantine-reset");
    return 0;
} catch (const std::exception &problem) {
    std::cerr << problem.what() << '\n';
    return 1;
}
