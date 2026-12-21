// Read-only driver observations from the exact linked Verilator debug tree.
struct WriterLaneState {
    bool row_valid, flushing, adapter_emitting, sending, all_offered, pair, retire;
    unsigned pending;
};

struct WriterCounters {
    unsigned pixel_offer = 0, pixel_accept = 0, pixel_hold_schedule = 0;
    unsigned pixel_hold_writer = 0, pixel_hold_flush = 0, pixel_hold_adapter = 0, pixel_hold_other = 0;
    unsigned band_starts = 0, band_flush = 0, ownership_grants = 0, locked_cycles = 0;
    unsigned waits_unlocked = 0, waits_other_owner = 0;
    unsigned stalls_aw_only = 0, stalls_w_only = 0, stalls_both_channels = 0;
    unsigned prevents_next_at_b_credit = 0, waits_band_final_b = 0;
    unsigned aw_w_pairs = 0, b_retired = 0, maximum_pending = 0;
    unsigned cross_lane_ready_on_pair = 0, waiting_at_other_pair = 0;
    bool was_flushing = false;
};

class ParallelAttribution {
    std::array<WriterCounters, lane_count> counters{};

public:
    void inspect(const Vsony_au0_parallel_picture_tb &dut) {
        const auto &root = *dut.rootp;
#define WRITER(N, FIELD) root.sony_au0_parallel_picture_tb__DOT__picture__DOT__slices__BRA__##N##__KET____DOT__writer__DOT__writer__DOT__##FIELD
#define ADAPTER(N) root.sony_au0_parallel_picture_tb__DOT__picture__DOT__slices__BRA__##N##__KET____DOT__writer__DOT__adapter__DOT__phase
#define ROW(N) root.__PVT__sony_au0_parallel_picture_tb__DOT__decoders__BRA__##N##__KET____DOT__row_decoder
#define SNAPSHOT(N) {bool(ROW(N)->pixels_valid), WRITER(N, state) == 2, ADAPTER(N) == 1, bool(WRITER(N, sending)), \
                     bool(WRITER(N, all_offered)), bool(WRITER(N, pair_accepted)), bool(WRITER(N, write_retired)), WRITER(N, pending_b)}
        const std::array<WriterLaneState, lane_count> snapshot = {{SNAPSHOT(0), SNAPSHOT(1), SNAPSHOT(2), SNAPSHOT(3),
                                                                   SNAPSHOT(4), SNAPSHOT(5), SNAPSHOT(6), SNAPSHOT(7)}};
#undef SNAPSHOT
#undef ROW
#undef ADAPTER
#undef WRITER
        const bool locked = root.sony_au0_parallel_picture_tb__DOT__picture__DOT__locked;
        const bool found = root.sony_au0_parallel_picture_tb__DOT__picture__DOT__found;
        const unsigned owner = root.sony_au0_parallel_picture_tb__DOT__picture__DOT__owner;
        const unsigned candidate = root.sony_au0_parallel_picture_tb__DOT__picture__DOT__candidate;
        const unsigned requests = root.sony_au0_parallel_picture_tb__DOT__picture__DOT__lane_awvalid |
                                  root.sony_au0_parallel_picture_tb__DOT__picture__DOT__lane_wvalid;
        const unsigned active = root.sony_au0_parallel_picture_tb__DOT__lane_active;
        const bool aw_block = dut.awvalid && !dut.awready;
        const bool w_block = dut.wvalid && !dut.wready;
        for (unsigned lane = 0; lane < lane_count; ++lane) {
            auto &count = counters[lane];
            const auto &state = snapshot[lane];
            const unsigned mask = 1 << lane;
            if (state.row_valid && (active & mask)) {
                ++count.pixel_offer;
                if (!(dut.pixel_output_enable & mask)) ++count.pixel_hold_schedule;
                else if (dut.pixels_ready & mask) ++count.pixel_accept;
                else {
                    ++count.pixel_hold_writer;
                    if (state.flushing) ++count.pixel_hold_flush;
                    else if (state.adapter_emitting) ++count.pixel_hold_adapter;
                    else ++count.pixel_hold_other;
                }
            }
            if (state.flushing) {
                ++count.band_flush;
                if (!count.was_flushing) ++count.band_starts;
                if (state.all_offered && !state.sending && state.pending != 0) ++count.waits_band_final_b;
                const bool room = state.pending < 7 || (state.pending == 7 && (!state.pair || state.retire));
                if (!state.all_offered && (!state.sending || state.pair) && !room) ++count.prevents_next_at_b_credit;
            }
            count.was_flushing = state.flushing;
            if (requests & mask) {
                if (!locked) ++count.waits_unlocked;
                else if (owner != lane) ++count.waits_other_owner;
            }
            if (!locked && found && candidate == lane) ++count.ownership_grants;
            if (locked && owner == lane) {
                ++count.locked_cycles;
                if (aw_block && w_block) ++count.stalls_both_channels;
                else if (aw_block) ++count.stalls_aw_only;
                else if (w_block) ++count.stalls_w_only;
            }
            count.aw_w_pairs += state.pair;
            count.b_retired += state.retire;
            count.maximum_pending = std::max(count.maximum_pending, state.pending);
            if (state.pair && (requests & ~mask)) ++count.cross_lane_ready_on_pair;
            if ((requests & mask) && locked && owner != lane && snapshot[owner].pair) ++count.waiting_at_other_pair;
        }
    }

    void print() const {
        for (unsigned lane = 0; lane < lane_count; ++lane) {
            const auto &p = counters[lane];
            std::cout << "PROFILE " << lane << ' ' << p.pixel_offer << ' ' << p.pixel_accept << ' '
                      << p.pixel_hold_schedule << ' ' << p.pixel_hold_writer << ' ' << p.pixel_hold_flush << ' '
                      << p.pixel_hold_adapter << ' ' << p.pixel_hold_other << ' ' << p.band_starts << ' ' << p.band_flush << ' '
                      << p.ownership_grants << ' ' << p.locked_cycles << ' ' << p.waits_unlocked << ' ' << p.waits_other_owner << ' '
                      << p.stalls_aw_only << ' ' << p.stalls_w_only << ' ' << p.stalls_both_channels << ' '
                      << p.prevents_next_at_b_credit << ' ' << p.waits_band_final_b << ' '
                      << p.aw_w_pairs << ' ' << p.b_retired << ' ' << p.maximum_pending << ' '
                      << p.cross_lane_ready_on_pair << ' ' << p.waiting_at_other_pair << std::endl;
        }
    }
};
