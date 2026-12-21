constexpr unsigned lane_count = 8;
constexpr unsigned all_lanes = 255;
constexpr unsigned picture_epoch = 0x2e;

template <typename Scalar>
unsigned field(Scalar value, unsigned lane, unsigned width) {
    return unsigned((uint64_t(value) >> (lane * width)) & ((uint64_t{1} << width) - 1));
}

template <std::size_t Size>
unsigned field(const VlWide<Size> &value, unsigned lane, unsigned width) {
    const unsigned offset = lane * width;
    const unsigned word = offset / 32;
    const unsigned shift = offset % 32;
    const uint64_t packed = uint64_t(value[word]) | (shift + width > 32 ? uint64_t(value[word + 1]) << 32 : 0);
    return unsigned((packed >> shift) & ((uint64_t{1} << width) - 1));
}

template <std::size_t Size>
void write_byte(VlWide<Size> &value, unsigned offset, unsigned byte) {
    require(offset % 8 == 0 && offset / 32 < Size && byte <= 255, "invalid packed lane byte");
    const unsigned shift = offset % 32;
    auto &word = value[offset / 32];
    word = (word & ~(uint32_t{255} << shift)) | (uint32_t(byte) << shift);
}

struct SliceState {
    unsigned start = 0, sent = 0, pending = 0;
    unsigned retired = 0, output_mb = 0, covered_bytes = 0, last_pixels = 0, done = 0;
    unsigned bits = 0, previous_bits = 0, source_stalls = 0, pixel_stalls = 0;
    bool seeded = false;
    std::array<bool, 384> covered{};
};

void load_sources(Vsony_au0_parallel_picture_tb &dut, const std::array<Source, lane_count> &sources) {
    for (unsigned word = 0; word < lane_count * 144 / 32; ++word) dut.event_prefix[word] = 0;
    dut.event_prefix_bytes = dut.event_cabac_start_byte = dut.slice_qpy = dut.event_prefix_last = 0;
    for (unsigned lane = 0; lane < lane_count; ++lane) {
        const auto &source = sources[lane];
        require(source.au == 0 && source.first_mb == first[lane] * mb_columns && source.macroblocks.size() == rows[lane] * mb_columns &&
                source.prefix_size <= 18 && source.start <= source.prefix_size && source.prefix_size < source.rbsp.size(),
                "parallel source does not match its fixed lane range");
        for (unsigned i = 0; i < source.prefix_size; ++i)
            write_byte(dut.event_prefix, lane * 144 + 8 * (source.prefix_size - i - 1), source.rbsp[i]);
        dut.event_prefix_bytes |= uint64_t(source.prefix_size) << (5 * lane);
        dut.event_cabac_start_byte |= uint64_t(source.start) << (5 * lane);
        dut.slice_qpy |= uint64_t(source.slice_qp) << (6 * lane);
        require(source.cb_offset == sources[0].cb_offset && source.cr_offset == sources[0].cr_offset,
                "original parallel chroma offsets differ");
        for (unsigned i = 0; i < 4; ++i)
            require(source.i16_weights[i] == sources[0].i16_weights[i] && source.cb_weights[i] == sources[0].cb_weights[i] &&
                    source.cr_weights[i] == sources[0].cr_weights[i], "original parallel 4x4 PPS matrices differ");
        for (unsigned i = 0; i < 16; ++i)
            require(source.i8_weights[i] == sources[0].i8_weights[i], "original parallel 8x8 PPS matrices differ");
    }
    dut.cb_offset = sources[0].cb_offset & 127;
    dut.cr_offset = sources[0].cr_offset & 127;
    dut.i16_weights = sources[0].i16_weights;
    dut.i8_weights = sources[0].i8_weights;
    dut.cb_weights = sources[0].cb_weights;
    dut.cr_weights = sources[0].cr_weights;
}

void reset_model(Vsony_au0_parallel_picture_tb &dut) {
    dut.clk = 0;
    dut.rst = 1;
    dut.start_valid = dut.memory_idle = dut.done_ready = dut.awready = dut.wready = dut.bvalid = 0;
    dut.event_valid = dut.slice_data_valid = dut.slice_data_last = dut.slice_data_error = 0;
    dut.accept_coefficients = dut.pixel_output_enable = 0;
    dut.eval();
    tick(dut);
    tick(dut);
    dut.rst = 0;
    dut.eval();
    require(!dut.busy && !dut.start_ready && !dut.done_valid && !dut.awvalid && !dut.wvalid,
            "parallel picture ignored the memory quiescence guard after reset");
}

void launch(Vsony_au0_parallel_picture_tb &dut, unsigned epoch) {
    dut.current_epoch = epoch;
    dut.surface_base = base;
    dut.surface_handle = handle;
    dut.start_valid = dut.memory_idle = 1;
    dut.eval();
    require(dut.start_ready && !dut.done_valid, "parallel picture could not obtain a clean lease");
    tick(dut);
    dut.start_valid = dut.memory_idle = 0;
    dut.eval();
    require(dut.busy && dut.done_epoch == epoch && dut.retired_slices == 0, "parallel picture captured the wrong lease");
}

void probe_partial_epoch(Vsony_au0_parallel_picture_tb &dut) {
    constexpr unsigned lane = 2;
    constexpr unsigned mask = 1 << lane;
    const unsigned lease = picture_epoch - 2;
    launch(dut, lease);
    dut.event_valid = mask;
    dut.eval();
    require((dut.event_ready & mask) != 0, "could not admit original partial-start probe lane");
    tick(dut);
    dut.current_epoch = lease + 1;
    dut.event_valid = mask;
    dut.slice_data_valid = dut.slice_data_last = dut.slice_data_error = mask;
    dut.slice_data_count = 1 << (2 * lane);
    for (unsigned word = 0; word < lane_count * 24 / 32; ++word) dut.slice_data[word] = 0;
    dut.accept_coefficients = dut.pixel_output_enable = mask;
    bool input_fault_transferred = false, failed_lane_retired = false;
    for (unsigned cycle = 0; cycle < 4096; ++cycle) {
        dut.eval();
        require(!dut.done_valid && !dut.start_ready && dut.busy && dut.done_epoch == lease && (dut.event_ready & mask) == 0 &&
                (dut.pixels_valid & ~mask) == 0 && (dut.codec_done_accepted & ~mask) == 0 && (dut.retired_slices & ~mask) == 0 &&
                !dut.awvalid && !dut.wvalid && !dut.bvalid,
                "partial start, duplicate lane event or invalidated lease crossed picture ownership");
        const bool accepted_error = (dut.slice_data_valid & dut.slice_data_ready & mask) != 0;
        if (dut.codec_done_accepted & mask) {
            require(input_fault_transferred && (dut.codec_error & mask) != 0 && (dut.end_of_slice & mask) == 0,
                    "original lane published success after receiving a source error");
            failed_lane_retired = true;
        }
        tick(dut);
        if (accepted_error) {
            input_fault_transferred = true;
            dut.slice_data_valid = dut.slice_data_last = dut.slice_data_error = 0;
        }
        if (failed_lane_retired && dut.retired_slices == mask) break;
    }
    require(input_fault_transferred && failed_lane_retired && dut.retired_slices == mask && !dut.done_valid,
            "canceled partial lease did not retain its forwarded one-lane failure");
    dut.event_valid = 0;
    reset_model(dut);
    std::cout << "PARTIAL " << lane << ' ' << lease << ' ' << lease + 1 << ' ' << mask << std::endl;
}

void check_pixels(const Vsony_au0_parallel_picture_tb &dut, const Source &source, SliceState &slice, unsigned lane) {
    const unsigned plane = field(dut.pixels_plane, lane, 2);
    const unsigned x0 = field(dut.pixels_x, lane, 4), y0 = field(dut.pixels_y, lane, 4);
    const bool wide = (dut.pixels_size8 & (1 << lane)) != 0;
    require(slice.output_mb < source.macroblocks.size() && (dut.pixels_error & (1 << lane)) == 0 && plane < 3 &&
            field(dut.pixels_address, lane, 16) == source.first_mb + slice.output_mb, "parallel pixel escaped its original lane or raster");
    const auto &expected = source.macroblocks[slice.output_mb];
    require(wide == (plane == 0 && expected.size8), "parallel pixel transform differs from original macroblock");
    const unsigned side = wide ? 8 : 4;
    const unsigned stride = plane == 0 ? 16 : 8;
    const unsigned plane_base = plane == 0 ? 0 : 256 + (plane - 1) * 64;
    require(x0 + side <= stride && y0 + side <= stride, "parallel block escaped its plane");
    for (unsigned y = 0; y < side; ++y) {
        for (unsigned x = 0; x < side; ++x) {
            const unsigned slot = y * side + x;
            const unsigned sample = plane_base + (y0 + y) * stride + x0 + x;
            const unsigned value = (dut.pixels[lane * 16 + slot / 4] >> (8 * (slot % 4))) & 255;
            require(!slice.covered[sample] && value == expected.pixels[sample],
                    "incorrect or duplicate parallel stock sample at MB " + std::to_string(source.first_mb + slice.output_mb));
            slice.covered[sample] = true;
            ++slice.covered_bytes;
        }
    }
}

void drive_inputs(Vsony_au0_parallel_picture_tb &dut, const std::array<Source, lane_count> &sources,
                  std::array<SliceState, lane_count> &runs, unsigned cycle, bool stalled) {
    dut.event_valid = dut.slice_data_valid = dut.slice_data_last = dut.slice_data_count = 0;
    dut.accept_coefficients = dut.pixel_output_enable = 0;
    for (unsigned lane = 0; lane < lane_count; ++lane) {
        const auto &source = sources[lane];
        auto &slice = runs[lane];
        const unsigned mask = 1 << lane;
        if (slice.start == 0) {
            const unsigned start_offer = stalled ? (lane == lane_count - 1 ? 32 : 1 + lane % 3) : 1;
            if (cycle >= start_offer) dut.event_valid |= mask;
            continue;
        }
        if (slice.done != 0) continue;
        const unsigned local = cycle - slice.start - 1;
        if (!stalled || (local + lane) % 4 == 3) dut.accept_coefficients |= mask;
        if (!stalled || (local + 3 * lane) % 4 == 0) dut.pixel_output_enable |= mask;
        if (slice.pending == 0 && slice.sent < source.rbsp.size() && (!stalled || (local + 2 * lane) % 4 == 0))
            slice.pending = std::min<unsigned>(3, source.rbsp.size() - slice.sent);
        if (slice.pending == 0) continue;
        dut.slice_data_valid |= mask;
        dut.slice_data_count |= slice.pending << (2 * lane);
        if (slice.sent + slice.pending == source.rbsp.size()) dut.slice_data_last |= mask;
        for (unsigned i = 0; i < slice.pending; ++i)
            write_byte(dut.slice_data, lane * 24 + 8 * i, source.rbsp[slice.sent + i]);
    }
}

void observe_lane(const Vsony_au0_parallel_picture_tb &dut, const Source &source, SliceState &slice, unsigned lane, unsigned cycle) {
    const unsigned mask = 1 << lane;
    if (slice.start == 0) {
        require((dut.pixels_valid & mask) == 0 && (dut.mb_terminate_valid & mask) == 0 && (dut.codec_done_accepted & mask) == 0,
                "unadmitted parallel lane exposed an output");
        if (dut.event_valid & dut.event_ready & mask) {
            slice.start = cycle;
            slice.sent = source.prefix_size;
        }
        return;
    }
    require((dut.event_ready & mask) == 0, "a lane reopened admission for the same picture");
    if (slice.done != 0) {
        require((dut.pixels_valid & mask) == 0 && (dut.mb_terminate_valid & mask) == 0 && (dut.codec_done_accepted & mask) == 0,
                "retired lane repeated an output");
        return;
    }
    require((dut.codec_error & mask) == 0, "parallel CABAC/reconstruction error at lane " + std::to_string(lane));
    const unsigned raw_bits = field(dut.bits_read, lane, 16);
    const unsigned range = field(dut.cod_range, lane, 9), offset = field(dut.cod_offset, lane, 9);
    const unsigned delta = (raw_bits - slice.previous_bits) & 65535;
    require(delta <= 9, "parallel CABAC committed beyond its bit window");
    slice.bits += delta;
    slice.previous_bits = raw_bits;
    if (!slice.seeded && slice.bits == 9) {
        require(range == 510 && offset == source.initial_offset, "wrong parallel CABAC seed");
        slice.seeded = true;
    }
    if (dut.slice_data_valid & mask) {
        if (dut.slice_data_ready & mask) {
            slice.sent += slice.pending;
            slice.pending = 0;
        } else ++slice.source_stalls;
    }
    if (dut.mb_terminate_valid & mask) {
        require(slice.seeded && slice.retired < source.macroblocks.size() &&
                bool(dut.mb_terminate_end & mask) == (slice.retired + 1 == source.macroblocks.size()), "wrong parallel terminate bin");
        const auto &expected = source.macroblocks[slice.retired++];
        require(slice.bits == expected.bits && range == expected.range && offset == expected.offset,
                "parallel CABAC checkpoint differs at original MB " + std::to_string(source.first_mb + slice.retired - 1));
    }
    if (dut.pixels_valid & mask) {
        if (dut.pixels_ready & mask) {
            check_pixels(dut, source, slice, lane);
            if (dut.pixels_last & mask) {
                require(slice.covered_bytes == 384, "parallel lane retired an incomplete macroblock");
                ++slice.output_mb;
                slice.last_pixels = cycle;
                slice.covered.fill(false);
                slice.covered_bytes = 0;
            }
        } else ++slice.pixel_stalls;
    }
    if (dut.codec_done_accepted & mask) {
        require((dut.end_of_slice & mask) != 0 && slice.output_mb == source.macroblocks.size() && slice.retired == slice.output_mb &&
                slice.sent == source.rbsp.size(), "parallel decoder completion lost source bytes, samples, or termination");
        slice.done = cycle;
        std::cout << "SLICE " << lane << ' ' << source.first_mb << ' ' << source.first_mb + slice.output_mb - 1 << ' '
                  << slice.output_mb << ' ' << slice.bits << ' ' << range << ' ' << offset << ' ' << slice.start << ' '
                  << slice.last_pixels << ' ' << slice.done << ' ' << slice.sent << ' ' << slice.source_stalls << ' '
                  << slice.pixel_stalls << std::endl;
    }
}

void replay(const std::array<Source, lane_count> &sources, const Picture &stock, const char *output, bool stalled) {
    Vsony_au0_parallel_picture_tb dut;
    load_sources(dut, sources);
    reset_model(dut);
    probe_partial_epoch(dut);
    launch(dut, picture_epoch);
    WriteModel memory(stock, stalled, false);
    std::array<SliceState, lane_count> runs{};
    unsigned last_b = 0, peak_live = 0;
    for (unsigned cycle = 1; cycle <= 25'000'000; ++cycle) {
        drive_inputs(dut, sources, runs, cycle, stalled);
        memory.drive(dut, cycle);
        dut.eval();
        require(!dut.protocol_fault && !dut.done_error && dut.done_epoch == picture_epoch,
                "parallel DDR protocol or picture lease fault");
        unsigned still_live = 0;
        for (unsigned lane = 0; lane < lane_count; ++lane) {
            observe_lane(dut, sources[lane], runs[lane], lane, cycle);
            still_live += runs[lane].start != 0 && runs[lane].done == 0;
        }
        peak_live = std::max(peak_live, still_live);
        if (dut.bvalid && dut.bready) last_b = cycle;
        memory.advance(dut, cycle);
        if (dut.done_valid) {
            unsigned sent = 0, macroblocks = 0, last_codec = 0;
            for (unsigned lane = 0; lane < lane_count; ++lane) {
                const auto &slice = runs[lane];
                require(slice.done != 0 && memory.writes[lane] == rows[lane] * beats_per_band && memory.retired[lane] == memory.writes[lane],
                        "parallel fence missed a distinct terminal or a tagged DDR B response");
                sent += slice.sent;
                macroblocks += slice.output_mb;
                last_codec = std::max(last_codec, slice.done);
            }
            require(dut.retired_slices == all_lanes && dut.done_base == base && dut.done_handle == handle && peak_live == lane_count &&
                    macroblocks == 32400 && memory.total_pairs == total_writes && cycle > last_codec && cycle > last_b &&
                    memory.pending == 0 && !memory.address && !memory.payload && !memory.held_address && !memory.held_payload &&
                    memory.received == stock, "parallel publication preceded ordered retirement or changed stock I420");
            std::ofstream result(output, std::ios::binary);
            result.write(reinterpret_cast<const char *>(memory.received.data()), memory.received.size());
            require(bool(result), "could not save output from the accepted parallel DDR writes");
            dut.bvalid = dut.event_valid = dut.slice_data_valid = 0;
            dut.awready = dut.wready = 0;
            for (unsigned hold = 0; hold < 4; ++hold) {
                tick(dut);
                require(dut.done_valid && !dut.done_error && !dut.start_ready && !dut.awvalid && !dut.wvalid &&
                        dut.done_epoch == picture_epoch && dut.done_base == base && dut.done_handle == handle,
                        "held parallel picture changed after publication");
            }
            dut.done_ready = 1;
            tick(dut);
            require(!dut.done_valid && !dut.busy, "parallel publication repeated");
            std::cout << "PICTURE " << cycle << ' ' << sent << ' ' << macroblocks << ' ' << frame_bytes << ' '
                      << memory.total_pairs << ' ' << memory.peak << ' ' << memory.reordered << ' ' << last_b << ' '
                      << last_codec << ' ' << peak_live << std::endl;
            return;
        }
        tick(dut);
    }
    throw std::runtime_error("parallel picture did not reach its all-eight DDR fence");
}
}

int main(int argc, char **argv) try {
    require(argc == 5, "usage: PARALLEL_AU0 VECTORS STOCK_I420 OUTPUT_I420 STALLED");
    std::ifstream vectors(argv[1]);
    std::array<Source, lane_count> sources{};
    for (auto &source : sources) require(read(vectors, source), "missing original Sony lane vectors");
    Source extra;
    require(!read(vectors, extra) && vectors.eof(), "source vectors outside the original IDR picture");
    const auto stalled = std::stoul(argv[4]);
    require(stalled <= 1, "unknown parallel source and DDR schedule");
    replay(sources, read_picture(argv[2]), argv[3], stalled != 0);
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
