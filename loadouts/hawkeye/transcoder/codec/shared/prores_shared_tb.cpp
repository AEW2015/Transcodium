#include "Vprores_shared_sim.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace {
constexpr unsigned HdBytes = 1920 * 1080 * 3 / 2;
constexpr unsigned DdrBytes = 1 << 24;
constexpr unsigned HdOffset = 0x800000;
constexpr unsigned OutputOffset = 0xb40000;
constexpr unsigned SlotOffset = 0x400000;
constexpr std::uint8_t Guard = 0x7d;

void require(bool correctness, const char* message) {
    if (!correctness) throw std::runtime_error(message);
}

bool bit(unsigned value, unsigned index) {
    return (value >> index) & 1;
}

std::vector<std::uint8_t> load(const std::string& path, unsigned offset, unsigned count) {
    std::ifstream input(path, std::ios::binary);
    std::vector<std::uint8_t> data(count);
    input.seekg(offset);
    input.read(reinterpret_cast<char*>(data.data()), count);
    require(input.gcount() == count, "short pinned fixture");
    return data;
}

struct Picture {
    std::vector<std::uint8_t> packet, nv12, av1;
};

std::vector<Picture> read_cases(const char* case_path, const char* expected) {
    std::ifstream cases(case_path);
    std::vector<Picture> pictures;
    std::string label, packet, nv12;
    unsigned packet_at, bytes, nv12_at, output, output_at = 0;
    while (cases >> label >> packet >> packet_at >> bytes >> nv12 >> nv12_at >> output) {
        pictures.push_back({load(packet, packet_at, bytes), load(nv12, nv12_at, HdBytes), load(expected, output_at, output)});
        output_at += output;
    }
    require(cases.eof() && pictures.size() >= 6 && pictures.size() % 6 == 0,
            "expected complete six-picture compressed and scaled fixture groups");
    return pictures;
}

#ifndef HAWKEYE_NATIVE_EMIF
struct Read {
    unsigned offset, id, beats;
    std::uint64_t due;
};
struct WriteAddr {
    unsigned offset, id;
};
struct WriteData {
    std::array<std::uint32_t, 8> data;
    std::uint32_t mask;
};
struct Reply {
    unsigned id, status, slot;
    std::uint64_t due;
};
#else
struct NativeRead {
    unsigned offset, beats;
    std::uint64_t due;
};
struct NativeWrite {
    unsigned offset;
    std::uint64_t due, mask;
    std::array<std::uint32_t, 16> words;
};
#endif

struct WaitCounter {
    unsigned pending = 0, maximum = 0;

    void observe(bool eligible, bool accepted) {
        pending = eligible && !accepted ? pending + 1 : 0;
        maximum = std::max(maximum, pending);
    }
};

unsigned owner_slot(unsigned offset) {
    return ((offset >> 22) & 1);
}

#ifdef HAWKEYE_TWO_SLOTS
struct Work {
    std::uint64_t arrival = 0, admission = 0, reader = 0, encoder = 0, publication = 0, release_at = 0;
    std::uint64_t read_beats = 0, write_beats = 0;
    unsigned sequence = 0;
    unsigned pixel_words = 0;
    bool live = false, inject_write_fault = false;
};
#endif

struct Lane {
    std::vector<std::uint8_t> ddr = std::vector<std::uint8_t>(DdrBytes, Guard);
#ifdef HAWKEYE_NATIVE_EMIF
    std::deque<NativeRead> reads;
    std::deque<NativeWrite> writes;
    WaitCounter native_command_wait;
    unsigned peak_read_queue = 0, peak_write_queue = 0;
#else
    std::deque<Read> reads;
    std::deque<Reply> replies;
    std::optional<WriteAddr> aw;
    std::optional<WriteData> w;
    std::array<WaitCounter, 4> read_address_wait{}, read_response_wait{}, write_address_wait{};
#endif
    std::uint64_t read_beats = 0, write_beats = 0;
    std::uint64_t arrival = 0, admission = 0, reader = 0, encoder = 0, publication = 0;
    std::uint64_t first_read = 0, first_write = 0, release_at = 0;
    unsigned next = 0;
    bool active = false, fault_attempt = false;
#ifdef HAWKEYE_TWO_SLOTS
    unsigned submitted = 0;
    std::array<Work, 2> work{};
#endif

#ifndef HAWKEYE_NATIVE_EMIF
    bool idle() const { return reads.empty() && replies.empty() && !aw && !w; }
#endif

#ifdef HAWKEYE_TWO_SLOTS
    bool slot_writes_retired(unsigned slot) const {
#ifdef HAWKEYE_NATIVE_EMIF
        return std::none_of(writes.begin(), writes.end(), [slot](const NativeWrite& write) {
            return owner_slot(write.offset) == slot;
        });
#else
        return std::none_of(replies.begin(), replies.end(), [slot](const Reply& reply) {
            return reply.slot == slot;
        });
#endif
    }
#endif
};

class Replay {
    Vprores_shared_sim dut;
    std::array<Lane, 2> lanes;
    const unsigned codec_period_ps;
    std::uint64_t memory_ticks = 0, codec_ticks = 0;
    std::optional<unsigned> read_held, reply_held;
    bool inject = false, fault_returned = false, context_reset_seen = false;
    bool overlapped = false;

    unsigned select(unsigned eligible) const {
        const unsigned preferred = memory_ticks % 2;
        return bit(eligible, preferred) ? preferred : 1 - preferred;
    }

    static unsigned offset(unsigned stream, std::uint64_t address, unsigned beats) {
        const std::uint64_t first = (stream + 1ul) << 25;
        require(address >= first && address + 32 * beats <= first + DdrBytes && (address & 31) == 0,
                "DDR request left its stream's aperture or was unaligned");
        return static_cast<unsigned>(address - first);
    }

    static bool guarded(const Lane& lane, unsigned from, unsigned count) {
        return std::all_of(lane.ddr.begin() + from, lane.ddr.begin() + from + count,
                           [](auto byte) { return byte == Guard; });
    }

    void observe_read_start(unsigned stream) {
        if (!bit(dut.read_started, stream)) return;
        auto& lane = lanes[stream];
#ifdef HAWKEYE_TWO_SLOTS
        auto& job = lane.work[bit(dut.read_slot, stream)];
        require(job.live && !job.reader, "HD read did not correspond to a live slot");
        job.reader = codec_ticks;
#else
        require(lane.active && !lane.reader, "HD read did not correspond to the accepted stream command");
        lane.reader = codec_ticks;
#endif
    }

#ifdef HAWKEYE_NATIVE_EMIF
#include "native_memory_edge.inc"
#else
    void memory_edge() {
        unsigned ar_eligible = 0, aw_eligible = 0, w_eligible = 0, read_eligible = 0, reply_eligible = 0;
        dut.rvalid = dut.bvalid = dut.rlast = 0;
        for (unsigned i = 0; i < 2; ++i) {
            const auto& lane = lanes[i];
            if (lane.reads.size() < 24 && bit(dut.arvalid, i)) ar_eligible |= 1u << i;
            if (!lane.aw && bit(dut.awvalid, i)) aw_eligible |= 1u << i;
            if (!lane.w && bit(dut.wvalid, i)) w_eligible |= 1u << i;
            if (!lane.reads.empty() && lane.reads.front().due <= memory_ticks) read_eligible |= 1u << i;
            if (!lane.replies.empty() && lane.replies.front().due <= memory_ticks) reply_eligible |= 1u << i;
        }
        dut.arready = ar_eligible && memory_ticks % 13 != 5 ? 1u << select(ar_eligible) : 0;
        dut.awready = aw_eligible && memory_ticks % 7 != 3 ? 1u << select(aw_eligible) : 0;
        dut.wready = w_eligible && memory_ticks % 11 != 7 ? 1u << select(w_eligible) : 0;
        if (!read_held && read_eligible) read_held = select(read_eligible);
        if (!reply_held && reply_eligible) reply_held = select(reply_eligible);
        if (read_held) {
            const unsigned i = *read_held;
            const auto& read = lanes[i].reads.front();
            dut.rvalid = 1u << i;
            dut.rlast = read.beats == 1 ? dut.rvalid : 0;
            dut.rid[i] = read.id;
            for (unsigned word = 0; word < 8; ++word) {
                std::uint32_t value = 0;
                for (unsigned byte = 0; byte < 4; ++byte)
                    value |= std::uint32_t(lanes[i].ddr[read.offset + 4 * word + byte]) << (8 * byte);
                dut.rdata[i][word] = value;
            }
        }
        if (reply_held) {
            const unsigned i = *reply_held;
            dut.bvalid = 1u << i;
            dut.bid[i] = lanes[i].replies.front().id;
            dut.bresp[i] = lanes[i].replies.front().status;
        }
        dut.eval();
        for (unsigned i = 0; i < 2; ++i) {
            auto& lane = lanes[i];
            for (unsigned id = 0; id < 4; ++id) {
                lane.read_address_wait[id].observe(bit(ar_eligible, i) && dut.arid[i] == id,
                                                   bit(dut.arvalid & dut.arready, i));
                lane.read_response_wait[id].observe(bit(read_eligible, i) && lane.reads.front().id == id,
                                                    bit(dut.rvalid & dut.rready, i));
                lane.write_address_wait[id].observe(bit(aw_eligible, i) && dut.awid[i] == id,
                                                    bit(dut.awvalid & dut.awready, i));
            }
        }
        if (read_held && bit(dut.rready, *read_held)) {
            auto& lane = lanes[*read_held];
            ++lane.read_beats;
            auto& read = lane.reads.front();
#ifdef HAWKEYE_TWO_SLOTS
            ++lane.work[owner_slot(read.offset)].read_beats;
#endif
            read.offset += 32;
            if (--read.beats == 0) lane.reads.pop_front();
            read_held.reset();
        }
        if (reply_held && bit(dut.bready, *reply_held)) {
            lanes[*reply_held].replies.pop_front();
            reply_held.reset();
        }
        for (unsigned i = 0; i < 2; ++i) {
            auto& lane = lanes[i];
            observe_read_start(i);
            if (bit(dut.arvalid & dut.arready, i)) {
                const unsigned count = dut.arlen[i] + 1;
                lane.reads.push_back({offset(i, dut.araddr[i], count), dut.arid[i], count, memory_ticks + 60});
            }
            if (bit(dut.awvalid & dut.awready, i)) lane.aw = WriteAddr{offset(i, dut.awaddr[i], 1), dut.awid[i]};
            if (bit(dut.wvalid & dut.wready, i)) {
                WriteData value{};
                for (unsigned k = 0; k < 8; ++k) value.data[k] = dut.wdata[i][k];
                value.mask = dut.wstrb[i];
                lane.w = value;
            }
            if (!lane.aw || !lane.w) continue;
            require(lane.aw->offset >= HdOffset, "AV1 or scaler overwrote compressed data");
            for (unsigned byte = 0; byte < 32; ++byte) {
                if (bit(lane.w->mask, byte)) lane.ddr[lane.aw->offset + byte] = lane.w->data[byte / 4] >> (8 * (byte % 4));
            }
            const unsigned slot = owner_slot(lane.aw->offset);
#ifdef HAWKEYE_TWO_SLOTS
            const bool fault_attempt = lane.work[slot].inject_write_fault;
#else
            const bool fault_attempt = lane.fault_attempt;
#endif
            const unsigned status = fault_attempt && lane.aw->id == 3 && !inject ? 2 : 0;
            if (status) inject = true;
            lane.replies.push_back({lane.aw->id, status, slot, memory_ticks + 16});
#ifdef HAWKEYE_TWO_SLOTS
            ++lane.work[slot].write_beats;
#endif
            lane.aw.reset();
            lane.w.reset();
            ++lane.write_beats;
        }
        dut.memory_clk = 1;
        dut.eval();
        dut.memory_clk = 0;
        dut.eval();
        ++memory_ticks;
    }
#endif

    void step() {
        constexpr unsigned MemoryPeriodPs = 5000, MemoryPhasePs = 1250, CodecPhasePs = 2500;
        const auto codec_rise = CodecPhasePs + codec_ticks * codec_period_ps;
        const auto codec_fall = codec_rise + codec_period_ps / 2;
        while (MemoryPhasePs + memory_ticks * MemoryPeriodPs < codec_rise) memory_edge();
#ifdef HAWKEYE_TWO_SLOTS
        overlapped |= lanes[0].submitted > lanes[0].next && lanes[1].submitted > lanes[1].next;
#else
        if (lanes[0].active && lanes[1].active) overlapped = true;
#endif
        for (unsigned i = 0; i < 2; ++i) {
            auto& lane = lanes[i];
#ifdef HAWKEYE_TWO_SLOTS
#ifdef HAWKEYE_NATIVE_EMIF
            if (bit(dut.decode_started, i)) {
                const auto& decode = lane.work[bit(dut.decode_slot, i)];
                require(decode.live, "native decode start did not correspond to a live slot");
                std::cout << "decode\t" << i << '\t' << decode.sequence << '\t' << codec_ticks << '\n';
            }
#endif
            auto& job = lane.work[lane.next % 2];
            if (bit(dut.granted, i)) {
                require(job.live && !job.encoder && job.sequence == lane.next,
                        "AV1 grant arrived outside the oldest live HD lease");
                job.encoder = codec_ticks;
            }
            if (bit(dut.pixel_transferred, i)) {
                constexpr unsigned PictureWords = 1920 * 1080 * 3 / 8;
                require(job.live && job.encoder && ++job.pixel_words <= PictureWords,
                        "encoder input did not match a live picture");
                if (job.pixel_words == PictureWords)
                    std::cout << "last_pixel\t" << i << '\t' << job.sequence << '\t' << codec_ticks << '\n';
            }
            if (bit(dut.last_byte_transferred, i)) {
                require(job.live && job.encoder, "last OBU byte did not match a live picture");
                std::cout << "last_byte\t" << i << '\t' << job.sequence << '\t' << codec_ticks << '\n';
            }
            if (bit(dut.publish_accepted, i)) {
                require(job.live && job.encoder && !job.publication &&
                        lane.slot_writes_retired(lane.next % 2),
                        "AV1 context publication preceded its final slot-local DDR response");
                job.publication = codec_ticks;
            }
#else
            if (bit(dut.granted, i)) {
                require(lane.active && !lane.encoder, "AV1 grant arrived outside the active HD lease");
                lane.encoder = codec_ticks;
            }
            if (bit(dut.publish_accepted, i)) {
                require(lane.active && lane.encoder && !lane.publication && lane.idle(),
                        "AV1 context publication preceded its final DDR response");
                lane.publication = codec_ticks;
            }
#endif
        }
        if (dut.context_reset_accepted && !dut.reset) {
            require(dut.context_reset_stream == 1 && dut.encoder_busy && dut.encoder_owner == 0,
                    "B reset did not occur while A owned the shared encoder");
            context_reset_seen = true;
            std::cout << "reset\t1\t0\t" << codec_ticks << std::endl;
        }
        dut.clk = 1;
        dut.eval();
        while (MemoryPhasePs + memory_ticks * MemoryPeriodPs < codec_fall) memory_edge();
        dut.clk = 0;
        dut.eval();
        ++codec_ticks;
    }

public:
    explicit Replay(unsigned codec_period) : codec_period_ps(codec_period) {
        dut.clk = dut.memory_clk = 0;
        dut.reset = 1;
        dut.command_valid = dut.force_keyframe = dut.release_valid = 0;
        for (unsigned i = 0; i < 8; ++i) step();
        dut.reset = 0;
        for (unsigned i = 0; i < 64; ++i) step();
        require(dut.quiesced == 3, "local DDR ports failed to calibrate");
    }

    void run(const std::array<std::vector<Picture>, 2>& frames, std::array<std::ofstream, 2>& out,
             std::string_view mode, unsigned period, bool staggered) {
#ifdef HAWKEYE_TWO_SLOTS
        const bool drop = mode == "drop";
        const bool reset_mode = mode == "reset";
        const auto release_begin = codec_ticks;
        const auto watchdog = release_begin + std::max<std::uint64_t>(80'000'000,
                frames[0].size() * std::uint64_t(std::max(period, 8'000'000u)));
        unsigned overlapping_admissions = 0, stale_release_probes = 0;
        while (lanes[0].next < frames[0].size() || lanes[1].next < frames[1].size() || dut.quiesced != 3) {
            require(codec_ticks < watchdog && !dut.recovery_required,
                    "two-slot shared replay timed out or demanded recovery");
            dut.command_valid = dut.force_keyframe = dut.release_valid = 0;
            for (unsigned i = 0; i < 2; ++i) {
                auto& lane = lanes[i];
                if (bit(dut.result_valid, i)) {
                    const unsigned slot = lane.next % 2;
                    auto& job = lane.work[slot];
                    const auto& picture = frames[i].at(lane.next);
                    const unsigned hd = HdOffset + slot * SlotOffset;
                    const unsigned av1 = OutputOffset + slot * SlotOffset;
                    require(job.live && job.reader && job.publication && job.sequence == lane.next &&
                            dut.result_sequence[i] == lane.next, "two-slot ordered completion differed");
                    require(std::equal(picture.nv12.begin(), picture.nv12.end(), lane.ddr.begin() + hd) &&
                            guarded(lane, hd + HdBytes, 64), "two-slot scaled picture or guards differed");
                    if (job.inject_write_fault) {
                        const auto& next = lane.work[1 - slot];
                        require(inject && dut.status[i] == 0xa2 && !dut.output_length[i] &&
                                next.live && next.sequence == lane.next + 1,
                                "write fault did not suppress publication while next same-stream slot remained live");
                        std::cout << "rejected\t" << i << '\t' << lane.next << '\t' << codec_ticks << std::endl;
                        fault_returned = true;
                        job = Work{};
                        ++lane.next;
                    } else {
                        unsigned phase_index = lane.next;
                        if (i == 1 && drop && lane.next > 2) phase_index -= 1;
                        if (i == 1 && reset_mode && lane.next >= 2) phase_index -= 2;
                        require(!dut.status[i] && bit(dut.keyframe, i) == (phase_index % 3 == 0) &&
                                dut.output_length[i] == picture.av1.size(), "two-slot AV1 output length or GOP phase differed");
                        require(std::equal(picture.av1.begin(), picture.av1.end(), lane.ddr.begin() + av1) &&
                                guarded(lane, av1 - 64, 64) && guarded(lane, av1 + picture.av1.size(), 64),
                                "two-slot AV1 bytes or guards differed");
                        out[i].write(reinterpret_cast<const char*>(lane.ddr.data() + av1), picture.av1.size());
                        out[i].flush();
                        std::cout << "frame\t" << i << '\t' << lane.next << '\t' << job.arrival << '\t' << job.admission
                                  << '\t' << job.reader << '\t' << job.encoder << '\t' << job.publication << '\t'
                                  << codec_ticks << '\t' << picture.av1.size() << '\t' << job.read_beats << '\t'
                                  << job.write_beats << std::endl;
                        job.release_at = codec_ticks + 200'000;
                        ++lane.next;
                    }
                }
                for (auto& job : lane.work) {
                    if (job.release_at && job.release_at - 1 == codec_ticks) {
                        require(!bit(dut.release_valid, i), "simultaneous host release probes on one stream");
                        dut.release_valid |= 1u << i;
                        dut.release_sequence[i] = job.sequence + 2;
                        ++stale_release_probes;
                    }
                    if (job.release_at && job.release_at == codec_ticks) {
                        require(!bit(dut.release_valid, i), "simultaneous host releases on one stream");
                        dut.release_valid |= 1u << i;
                        dut.release_sequence[i] = job.sequence;
                        job = Work{};
                    }
                }
                if (lane.submitted == frames[i].size()) continue;
                const auto due = release_begin + lane.submitted * std::uint64_t(period) + (staggered && i ? period / 2 : 0);
                if (period && codec_ticks < due) continue;
                const unsigned slot = lane.submitted % 2;
                auto& job = lane.work[slot];
                const bool force = reset_mode && i == 1 && lane.submitted == 2;
                if (force && (lane.work[0].live || lane.work[1].live || !dut.encoder_busy || dut.encoder_owner != 0)) continue;
                if (force) dut.force_keyframe |= 1u << i;
                dut.sequence_id[i] = lane.submitted;
                dut.input_length[i] = frames[i][lane.submitted].packet.size();
                dut.pts[i] = 1000 * lane.submitted;
                dut.eval();
                if (job.live) {
                    require(!bit(dut.command_ready, i), "stale host release exposed a live output slot for overwrite");
                    continue;
                }
                if (!bit(dut.command_ready, i)) continue;
                const auto& picture = frames[i][lane.submitted];
                const unsigned offset = slot * SlotOffset;
                std::copy(picture.packet.begin(), picture.packet.end(), lane.ddr.begin() + offset);
                std::fill_n(lane.ddr.begin() + HdOffset + offset, HdBytes + 64, Guard);
                std::fill_n(lane.ddr.begin() + OutputOffset + offset - 64, 65536 + 128, Guard);
                job.arrival = period ? due : codec_ticks;
                job.admission = codec_ticks;
                job.sequence = lane.submitted;
                job.live = true;
                job.inject_write_fault = drop && i == 1 && lane.submitted == 2;
                if (lane.submitted > lane.next) ++overlapping_admissions;
                ++lane.submitted;
                dut.command_valid |= 1u << i;
            }
            step();
        }
        const bool lookahead_covered = period || overlapping_admissions > 0;
        const auto expected_releases = frames[0].size() + frames[1].size() - unsigned(drop);
        require(overlapped && lookahead_covered && stale_release_probes == expected_releases &&
                drop == fault_returned && reset_mode == context_reset_seen && !dut.encoder_busy,
                "two-slot replay omitted same-stream lookahead, overlap or stale output-release tests");
        std::cout << "overlap\t" << overlapping_admissions << '\t' << stale_release_probes << '\n';
#else
        const bool reset_mode = mode == "reset";
        const auto release_begin = codec_ticks;
        while (lanes[0].next < frames[0].size() || lanes[1].next < frames[1].size() || dut.quiesced != 3) {
            require(codec_ticks < 80'000'000 && !dut.recovery_required, "shared replay timed out or demanded recovery");
            dut.command_valid = dut.force_keyframe = dut.release_valid = 0;
            for (unsigned i = 0; i < 2; ++i) {
                auto& lane = lanes[i];
                if (bit(dut.result_valid, i)) {
                    require(lane.active && lane.reader && lane.publication && dut.result_sequence[i] == lane.next && lane.idle(),
                            "terminal result escaped ordering or the memory fence");
                    lane.active = false;
                    if (lane.fault_attempt) {
                        require(inject && dut.status[i] == 0xa2 && !dut.output_length[i],
                                "failed egress advanced the output surface");
                        fault_returned = true;
                        lane.fault_attempt = false;
                        std::cout << "rejected\t" << i << '\t' << lane.next << '\t' << codec_ticks << std::endl;
                    } else {
                        const auto& picture = frames[i][lane.next];
                        const unsigned phase = reset_mode && i == 1 && lane.next >= 2 ? lane.next - 2 : lane.next;
                        require(!dut.status[i] && bit(dut.keyframe, i) == (phase % 3 == 0) &&
                                dut.output_length[i] == picture.av1.size(), "result metadata or AV1 GOP phase mismatched");
                        require(std::equal(picture.nv12.begin(), picture.nv12.end(), lane.ddr.begin() + HdOffset) &&
                                guarded(lane, HdOffset + HdBytes, 64), "scaled surface differed from the visible-plane oracle");
                        require(std::equal(picture.av1.begin(), picture.av1.end(), lane.ddr.begin() + OutputOffset) &&
                                guarded(lane, OutputOffset - 64, 64) && guarded(lane, OutputOffset + picture.av1.size(), 64),
                                "encoded packet differed from its isolated oracle or violated its output guards");
                        out[i].write(reinterpret_cast<const char*>(lane.ddr.data() + OutputOffset), picture.av1.size());
                        out[i].flush();
                        require(out[i].good(), "could not write the fenced output packet");
                        std::cout << "frame\t" << i << '\t' << lane.next << '\t' << lane.arrival << '\t' << lane.admission
                                  << '\t' << lane.reader
                                  << '\t' << lane.encoder << '\t' << lane.publication << '\t' << codec_ticks << '\t'
                                  << picture.av1.size() << '\t' << lane.read_beats - lane.first_read << '\t'
                                  << lane.write_beats - lane.first_write << std::endl;
                        ++lane.next;
                        lane.release_at = codec_ticks + 1;
                    }
                }
                if (lane.release_at && lane.release_at == codec_ticks) {
                    dut.release_valid |= 1u << i;
                    dut.release_sequence[i] = lane.next - 1;
                    lane.release_at = 0;
                }
                if (!bit(dut.command_ready, i) || lane.active || lane.next == frames[i].size()) continue;
                const auto due = release_begin + lane.next * std::uint64_t(period) + (staggered && i ? period / 2 : 0);
                if (period && codec_ticks < due) continue;
                const bool force = reset_mode && i == 1 && lane.next == 2;
                if (force && (!dut.encoder_busy || dut.encoder_owner != 0)) continue;
                const auto& picture = frames[i][lane.next];
                std::copy(picture.packet.begin(), picture.packet.end(), lane.ddr.begin());
                std::fill_n(lane.ddr.begin() + HdOffset, HdBytes + 64, Guard);
                std::fill_n(lane.ddr.begin() + OutputOffset - 64, 65536 + 128, Guard);
                lane.arrival = period ? due : codec_ticks;
                lane.admission = codec_ticks;
                lane.reader = lane.encoder = lane.publication = 0;
                lane.first_read = lane.read_beats;
                lane.first_write = lane.write_beats;
                lane.active = true;
                lane.fault_attempt = reset_mode && i == 1 && lane.next == 4 && !fault_returned;
                dut.input_length[i] = picture.packet.size();
                dut.sequence_id[i] = lane.next;
                dut.pts[i] = 1000 * lane.next;
                dut.command_valid |= 1u << i;
                if (force) dut.force_keyframe |= 1u << i;
            }
            step();
        }
        require(overlapped && reset_mode == context_reset_seen && reset_mode == fault_returned && !dut.encoder_busy,
                "shared replay skipped overlap, context reset or ordered failed-write recovery");
#endif
        for (unsigned i = 0; i < 2; ++i) {
            const auto& lane = lanes[i];
#ifdef HAWKEYE_NATIVE_EMIF
            require(lane.writes.empty() && lane.reads.empty(), "native memory still had commands at final quiesce");
            std::cout << "native_ddr\t" << i << '\t' << (i ? 512 : 256) << '\t' << lane.read_beats
                      << '\t' << lane.write_beats << '\t' << lane.native_command_wait.maximum
                      << '\t' << lane.peak_read_queue << '\t' << lane.peak_write_queue << '\n';
#else
            for (unsigned id : {0u, 2u, 3u}) {
                std::cout << "ddr\t" << i << '\t' << id << '\t' << lane.read_address_wait[id].maximum
                          << '\t' << lane.read_response_wait[id].maximum << '\t' << lane.write_address_wait[id].maximum
                          << '\n';
            }
#endif
        }
    }
};
}

int main(int argc, const char** argv) try {
    require(argc == 11, "usage: Vprores_shared_sim A.cases A.expected A.obu B.cases B.expected B.obu mode arrival_period stagger clock_period_ps");
    const auto mode = std::string_view(argv[7]);
    require(mode == "normal" || mode == "reset" || mode == "drop", "unknown replay mode");
    const std::array pictures = {read_cases(argv[1], argv[2]), read_cases(argv[4], argv[5])};
    require(pictures[0].size() == pictures[1].size(), "shared replay requires equal picture counts");
#ifndef HAWKEYE_TWO_SLOTS
    require(pictures[0].size() == 6, "extended replays require the two-slot model");
#endif
    require(mode == "normal" || pictures[0].size() == 6, "fault and reset modes require six-picture fixtures");
    std::array out{std::ofstream(argv[3], std::ios::binary), std::ofstream(argv[6], std::ios::binary)};
    Replay{static_cast<unsigned>(std::stoul(argv[10]))}.run(
        pictures, out, mode, std::stoul(argv[8]), std::string_view(argv[9]) == "staggered");
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
