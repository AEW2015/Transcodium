#include "Vprores_lane_sim.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
constexpr uint64_t DdrBase = 0x02000000;
#if defined(HAWKEYE_TEST_HEVC) || defined(HAWKEYE_TEST_SWITCH)
constexpr uint64_t DdrCapacity = 0x04000000;
constexpr uint64_t ReferenceBase = 0x01000000;
constexpr unsigned ReferenceSize = 3840 * 2160 * 3 / 2;
#else
constexpr uint64_t DdrCapacity = 0x01000000;
#endif
constexpr unsigned HdSize = 1920 * 1080 * 3 / 2;
constexpr uint64_t HdOffset = 0x00800000;
constexpr uint64_t OutputOffset = 0x00b40000;
constexpr uint8_t Guard = 0x7d;

void check(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
}

std::vector<uint8_t> load(const std::string& path, unsigned offset, unsigned size) {
    std::vector<uint8_t> bytes(size);
    std::ifstream stream(path, std::ios::binary);
    stream.seekg(offset);
    stream.read(reinterpret_cast<char*>(bytes.data()), size);
    check(stream.gcount() == size, "short input fixture: " + path);
    return bytes;
}

struct Picture {
    std::string name;
    std::vector<uint8_t> compressed, scaled, expected;
#if defined(HAWKEYE_TEST_HEVC) || defined(HAWKEYE_TEST_SWITCH)
    bool hevc = true;
    unsigned committed_slot;
    uint32_t decoded_crc;
#endif
};

#if defined(HAWKEYE_TEST_HEVC) || defined(HAWKEYE_TEST_SWITCH)
uint32_t crc32(const uint8_t* bytes, unsigned size) {
    std::array<uint32_t, 256> table;
    for (uint32_t value = 0; value < table.size(); ++value) {
        uint32_t crc = value;
        for (unsigned bit = 0; bit < 8; ++bit)
            crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
        table[value] = crc;
    }
    uint32_t crc = 0xffffffff;
    for (unsigned index = 0; index < size; ++index)
        crc = (crc >> 8) ^ table[(crc ^ bytes[index]) & 0xff];
    return ~crc;
}
#endif

struct Address {
    uint64_t offset;
    unsigned id;
};

struct ReadBurst : Address {
    unsigned beats;
    uint64_t at;
};

struct WriteBeat {
    std::array<uint32_t, 8> words;
    uint32_t strobe;
};

struct Reply {
    unsigned id;
    uint64_t at;
};

class Test {
public:
    Test() : ddr(DdrCapacity, Guard) {
        dut.clk = dut.memory_clk = 0;
        dut.command_valid = dut.release_valid = 0;
#ifdef HAWKEYE_TEST_SWITCH
        dut.swap_valid = 0;
        dut.swap_persona_id = 1;
#endif
        dut.reset = 1;
        for (unsigned tick = 0; tick < 8; ++tick) step();
        dut.reset = 0;
        wait_for([this] { return dut.quiesced; }, "initial calibration");
    }

    void invalid_address(const Picture& frame) {
        auto previous = read_beats + write_beats;
        submit(frame, 1, true, true);
        wait_for([this] { return dut.result_valid; }, "invalid descriptor");
        check(dut.result_sequence == 1 && dut.status == 0xe1 && dut.output_length == 0,
              "translated range violation did not complete in order");
        step();
        check(previous == read_beats + write_beats && dut.quiesced, "invalid descriptor touched DDR");
    }

    void run(const Picture& frame, unsigned sequence, bool force, bool expect_keyframe, std::ostream& capture,
             unsigned next_persona = 0) {
        const auto old_reads = read_beats;
        const auto old_writes = write_beats;
#ifdef HAWKEYE_TEST_SWITCH
        const unsigned present = frame.hevc ? 2 : 1;
        const unsigned previous_epoch = dut.active_epoch;
        check(dut.active_persona == present && dut.control_status == 1, "wrong persona accepted a frame");
#endif
        std::copy(frame.compressed.begin(), frame.compressed.end(), ddr.begin());
        if (!frame.scaled.empty()) std::fill_n(ddr.begin() + HdOffset, HdSize + 64, Guard);
        std::fill_n(ddr.begin() + OutputOffset - 64, 65536 + 128, Guard);
        const uint64_t arrival = codec_cycles;
        submit(frame, sequence, force, false);
#ifdef HAWKEYE_TEST_SWITCH
        if (next_persona) {
            check(dut.swap_ready, "static control interface refused a running swap");
            dut.swap_persona_id = next_persona;
            dut.swap_valid = 1;
            step();
            dut.swap_valid = 0;
            check(!dut.command_ready && !dut.isolated && dut.control_state == 3,
                  "swap failed to stop admissions and drain resident persona");
        }
#endif
        wait_for([this] { return dut.result_valid; }, frame.name.c_str());
        const uint64_t completion = codec_cycles;
        check(dut.result_sequence == sequence && dut.status == 0 && dut.keyframe == expect_keyframe &&
              dut.output_length == frame.expected.size(), "unexpected result for " + frame.name);
        check(reads.empty() && replies.empty() && !aw && !w && !dut.recovery_required,
              "result published ahead of the AXI fences");
#if defined(HAWKEYE_TEST_HEVC) || defined(HAWKEYE_TEST_SWITCH)
        if (frame.hevc) {
            auto reference = ReferenceBase * (frame.committed_slot + 1);
            check(crc32(ddr.data() + reference, ReferenceSize) == frame.decoded_crc &&
                  guarded(reference + ReferenceSize, 64), "decoded HEVC reference differs from oracle for " + frame.name);
        }
#endif
        if (!frame.scaled.empty())
            check(std::equal(frame.scaled.begin(), frame.scaled.end(), ddr.begin() + HdOffset) &&
                  guarded(HdOffset + HdSize, 64), "scaled plane differs from independent oracle for " + frame.name);
        check(std::equal(frame.expected.begin(), frame.expected.end(), ddr.begin() + OutputOffset),
              "encoded data differs from independent oracle for " + frame.name);
        check(guarded(OutputOffset - 64, 64) && guarded(OutputOffset + dut.output_length, 64),
              "DMA wrote outside the expected window");
        capture.write(reinterpret_cast<char*>(ddr.data() + OutputOffset), dut.output_length);
        check(capture.good(), "could not save capture");
        const unsigned output_length = dut.output_length;
#ifdef HAWKEYE_TEST_SWITCH
        if (previous_swap_output) {
            std::cout << "last_old_to_first_new_output_codec_cycles=" << completion - previous_swap_output << '\n';
            previous_swap_output = 0;
        }
#endif

        step();
        dut.release_valid = 1;
        dut.release_sequence = sequence + 1;
        step();
        check(!dut.command_ready && !dut.quiesced, "wrong sequence released active output");
#ifdef HAWKEYE_TEST_SWITCH
        if (next_persona)
            check(!dut.isolated && dut.active_epoch == previous_epoch && dut.control_state == 3,
                  "PR controller isolated before the old host output lease retired");
#endif
        dut.release_sequence = sequence;
        step();
        dut.release_valid = 0;
        wait_for([this] { return dut.command_ready; }, "output lease release");
#ifdef HAWKEYE_TEST_SWITCH
        if (next_persona) {
            check(dut.active_persona == next_persona && dut.active_epoch == previous_epoch + 1,
                  "PR controller admitted a frame before verifying the new persona");
            previous_swap_output = completion;
        }
#endif
        std::cout << frame.name << " sequence=" << sequence << " keyframe=" << expect_keyframe
                  << " bytes=" << output_length << " read_beats=" << read_beats - old_reads
                  << " write_beats=" << write_beats - old_writes
                  << " elapsed_codec_cycles=" << completion - arrival << '\n';
    }

private:
    Vprores_lane_sim dut;
    std::vector<uint8_t> ddr;
    std::deque<ReadBurst> reads;
    std::deque<Reply> replies;
    std::optional<Address> aw;
    std::optional<WriteBeat> w;
    uint64_t memory_cycles = 0, codec_cycles = 0, read_beats = 0, write_beats = 0;
#ifdef HAWKEYE_TEST_SWITCH
    uint64_t previous_swap_output = 0;
#endif

    bool guarded(uint64_t offset, unsigned count) const {
        return std::all_of(ddr.begin() + offset, ddr.begin() + offset + count,
                           [](uint8_t value) { return value == Guard; });
    }

    void submit(const Picture& frame, unsigned sequence, bool force, bool wrong_address) {
        check(dut.command_ready, "persona did not accept next descriptor");
        dut.sequence_id = sequence;
        dut.input_length = frame.compressed.size();
        dut.force_keyframe = force;
        dut.use_wrong_address = wrong_address;
        dut.command_valid = 1;
        step();
        dut.command_valid = 0;
    }

    template<typename Predicate>
    void wait_for(Predicate done, const char* phase) {
        for (unsigned ticks = 0; !done(); ++ticks) {
            if (ticks == 40'000'000) throw std::runtime_error(std::string("timed out during ") + phase);
            step();
        }
    }

    static uint64_t offset(uint64_t address, unsigned beats) {
        check(address >= DdrBase && address <= DdrBase + DdrCapacity - beats * 32 &&
              (address & 31) == 0, "persona issued an invalid DDR operation");
        return address - DdrBase;
    }

    void memory_edge() {
        dut.awready = !aw && memory_cycles % 7 != 3;
        dut.wready = !w && memory_cycles % 11 != 7;
        dut.arready = reads.size() < 24 && memory_cycles % 13 != 5;
        dut.bvalid = !replies.empty() && replies.front().at <= memory_cycles;
        if (dut.bvalid) dut.bid = replies.front().id;
        dut.rvalid = !reads.empty() && reads.front().at <= memory_cycles;
        if (dut.rvalid) {
            const auto& read = reads.front();
            dut.rlast = read.beats == 1;
            dut.rid = read.id;
            for (unsigned word = 0; word < 8; ++word) {
                uint32_t value = 0;
                for (unsigned byte = 0; byte < 4; ++byte)
                    value |= uint32_t(ddr[read.offset + 4 * word + byte]) << (8 * byte);
                dut.rdata[word] = value;
            }
        }
        dut.eval();
#ifdef HAWKEYE_TEST_SWITCH
        if (dut.isolated)
            check(!dut.awvalid && !dut.wvalid && !dut.arvalid, "traffic escaped the isolated persona");
#endif

        if (dut.bvalid && dut.bready) replies.pop_front();
        if (dut.rvalid && dut.rready) {
            auto& read = reads.front();
            ++read_beats;
            read.offset += 32;
            if (--read.beats == 0) reads.pop_front();
        }
        if (dut.arvalid && dut.arready)
            reads.push_back({{offset(dut.araddr, dut.arlen + 1), dut.arid}, unsigned(dut.arlen) + 1,
                             memory_cycles + 60});
        if (dut.awvalid && dut.awready) aw = Address{offset(dut.awaddr, 1), dut.awid};
        if (dut.wvalid && dut.wready) {
            WriteBeat beat{};
            for (unsigned word = 0; word < 8; ++word) beat.words[word] = dut.wdata[word];
            beat.strobe = dut.wstrb;
            w = beat;
        }
        if (aw && w) {
            check(aw->offset >= HdOffset, "persona overwrote compressed input");
            for (unsigned byte = 0; byte < 32; ++byte) {
                if ((w->strobe >> byte) & 1) ddr[aw->offset + byte] = w->words[byte / 4] >> (8 * (byte % 4));
            }
            replies.push_back({aw->id, memory_cycles + 16});
            aw.reset();
            w.reset();
            ++write_beats;
        }
        dut.memory_clk = 1;
        dut.eval();
        dut.memory_clk = 0;
        dut.eval();
        ++memory_cycles;
    }

    void step() {
        memory_edge();
#ifdef HAWKEYE_TEST_SWITCH
        dut.memory_idle = reads.empty() && replies.empty() && !aw && !w;
#endif
        dut.clk = 1;
        dut.eval();
        memory_edge();
        dut.clk = 0;
        dut.eval();
        ++codec_cycles;
    }
};
}  // namespace

int main(int argc, const char** argv) try {
    check(argc == 4, "usage: Vprores_lane_sim cases.txt expected.obu capture.obu");
    std::ifstream cases(argv[1]);
    std::ofstream capture(argv[3], std::ios::binary);
    check(cases.good() && capture.good(), "open cases or capture failed");
    std::vector<Picture> frames;
    unsigned output_position = 0;
    Picture frame;
    std::string packet;
    unsigned offset, bytes, output_size;
#ifdef HAWKEYE_TEST_SWITCH
    std::string codec, scaled;
    unsigned scaled_offset;
    while (cases >> frame.name >> codec >> packet >> offset >> bytes >> scaled >> scaled_offset
                 >> frame.committed_slot >> frame.decoded_crc >> output_size) {
        frame.hevc = codec == "hevc";
        frame.compressed = load(packet, offset, bytes);
        frame.scaled = frame.hevc ? std::vector<uint8_t>{} : load(scaled, scaled_offset, HdSize);
#elif defined(HAWKEYE_TEST_HEVC)
    while (cases >> frame.name >> packet >> offset >> bytes >> frame.committed_slot >> frame.decoded_crc >> output_size) {
        frame.compressed = load(packet, offset, bytes);
#else
    std::string scaled;
    unsigned scaled_offset;
    while (cases >> frame.name >> packet >> offset >> bytes >> scaled >> scaled_offset >> output_size) {
        frame.compressed = load(packet, offset, bytes);
        frame.scaled = load(scaled, scaled_offset, HdSize);
#endif
        frame.expected = load(argv[2], output_position, output_size);
        output_position += output_size;
        frames.push_back(std::move(frame));
    }
#ifdef HAWKEYE_TEST_SWITCH
    check(frames.size() == 4, "expected ProRes, HEVC I/P, and ProRes");
#elif defined(HAWKEYE_TEST_HEVC)
    check(frames.size() == 6 || frames.size() == 15, "expected a six- or fifteen-picture HEVC replay");
#else
    check(frames.size() == 6, "expected a six-picture ProRes replay");
#endif
    Test simulation;
    simulation.invalid_address(frames.front());
#ifdef HAWKEYE_TEST_SWITCH
    simulation.run(frames[0], 2, false, true, capture, 2);
    simulation.run(frames[1], 3, false, true, capture);
    simulation.run(frames[2], 4, false, false, capture, 1);
    simulation.run(frames[3], 5, false, true, capture);
#else
    for (unsigned i = 0; i < frames.size(); ++i)
        simulation.run(frames[i], i + 2, false, i % 3 == 0, capture);
    if (frames.size() == 6) {
        simulation.run(frames.front(), 8, false, true, capture);
        simulation.run(frames.front(), 9, true, true, capture);
    }
#endif
    std::cout << "CODEC_PERSONA_LANE: PASS\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
