#include "Vhevc_uhd_cu_reader_pack4.h"
#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <deque>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

constexpr unsigned pair_words = 192;
constexpr unsigned frame_words = 60 * 68 * pair_words;
constexpr unsigned reads_per_pair = 96;
constexpr uint64_t surface_base = 0x10100000;

static void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

static void edge(Vhevc_uhd_cu_reader_pack4& rtl) {
    rtl.clk = 1;
    rtl.eval();
    rtl.clk = 0;
    rtl.eval();
}

static uint32_t data_word(uint64_t address, unsigned subword) {
    uint32_t seed = static_cast<uint32_t>((address >> 5) * 0x9e3779b9U + subword * 0x6c8e9cf5U);
    seed ^= seed >> 13;
    seed *= 0x85ebca6bU;
    return seed ^ (seed >> 11);
}

static unsigned source_byte(uint64_t address) {
    const unsigned lane = address & 31;
    return (data_word(address & ~uint64_t(31), lane / 4) >> (8 * (lane % 4))) & 255;
}

static uint32_t expected_sample(unsigned word) {
    const unsigned pair = word / pair_words;
    const unsigned band = pair / 60, column = pair % 60;
    const unsigned unit = (word % pair_words) / 96;
    const unsigned local = word % 96;
    const bool chroma = local >= 64;
    const unsigned plane = chroma ? (local - 64) / 16 : 0;
    const unsigned plane_word = chroma ? (local - 64) % 16 : local;
    const unsigned tile_width = chroma ? 8 : 16;
    const unsigned words_per_row = tile_width / 4;
    const unsigned x = column * (2 * tile_width) + unit * tile_width + (plane_word % words_per_row) * 4;
    const unsigned y = std::min(band * tile_width + plane_word / words_per_row, chroma ? 539U : 1079U);
    const unsigned pitch = chroma ? 1920 : 3840;
    const uint64_t base = surface_base + (chroma ? 8294400 + plane * 2073600 : 0);
    uint32_t packed = 0;
    for (unsigned lane = 0; lane < 4; ++lane) {
        const uint64_t top = base + uint64_t(2 * y) * pitch + 2 * (x + lane);
        const unsigned sum = source_byte(top) + source_byte(top + 1) +
                             source_byte(top + pitch) + source_byte(top + pitch + 1);
        packed |= ((sum + 2) / 4) << (8 * lane);
    }
    return packed;
}

static void cancel_on_final_return(Vhevc_uhd_cu_reader_pack4& rtl) {
    rtl.luma_base = surface_base + 0x1000000;
    rtl.chroma_base = rtl.luma_base + 8294400;
    rtl.cmd_valid = 1;
    rtl.eval();
    require(rtl.cmd_ready, "reset prelude could not submit");
    edge(rtl);
    rtl.cmd_valid = 0;
    rtl.arready = 1;
    rtl.sample_ready = 0;
    std::deque<uint64_t> pending;
    unsigned retired = 0;
    for (unsigned cycle = 0; retired < reads_per_pair && cycle < 150; ++cycle) {
        rtl.rvalid = rtl.rlast = !pending.empty();
        if (!pending.empty()) {
            for (unsigned word = 0; word < 8; word++) rtl.rdata[word] = data_word(pending.front(), word);
        }
        rtl.eval();
        if (rtl.arvalid) pending.push_back(rtl.araddr);
        if (rtl.rvalid && rtl.rready) {
            pending.pop_front();
            ++retired;
        }
        require(!rtl.sample_valid && !rtl.done_valid, "incomplete reset prelude published output");
        edge(rtl);
    }
    require(retired == reads_per_pair && pending.empty() && !rtl.sample_valid && !rtl.done_valid,
            "reset did not land immediately after accepting the final line");
    rtl.reset = 1;
    rtl.arready = rtl.rvalid = rtl.rlast = 0;
    edge(rtl);
    require(!rtl.arvalid && !rtl.rready && !rtl.sample_valid && !rtl.done_valid && !rtl.cmd_ready,
            "obsolete frame appeared while the leaf was reset");
    rtl.reset = 0;
    rtl.eval();
    require(rtl.cmd_ready && !rtl.sample_valid && !rtl.done_valid, "canceled frame survived reset");
}

int main(int argc, char** argv) {
    try {
        require(argc == 3, "usage: reader_tb clean|rresp|rlast|descriptor|reset-cancel output_prefix");
        const std::string mode = argv[1];
        const std::string prefix = argv[2];
        const bool read_fault = mode == "rresp" || mode == "rlast";
        const bool clean = mode == "clean" || mode == "reset-cancel";
        require(clean || mode == "descriptor" || read_fault, "unknown mode");
        const unsigned expected_words = read_fault ? pair_words : clean ? frame_words : 0;
        const unsigned expected_status = read_fault ? 2 : clean ? 0 : 1;
        Vhevc_uhd_cu_reader_pack4 rtl;
        std::ofstream pixels(prefix + ".words", std::ios::binary), address_log(prefix + ".ar", std::ios::binary);
        std::ofstream events(prefix + ".events", std::ios::binary);
        require(pixels.good() && address_log.good() && events.good(), "failed to open trace files");
        rtl.clk = 0;
        rtl.reset = 1;
        rtl.cmd_valid = 0;
        rtl.done_ready = 0;
        rtl.arready = rtl.rvalid = rtl.rlast = rtl.sample_ready = 0;
        rtl.rresp = 0;
        for (int index = 0; index < 3; index++) edge(rtl);
        rtl.reset = 0;
        if (mode == "reset-cancel") cancel_on_final_return(rtl);
        rtl.luma_base = surface_base;
        rtl.chroma_base = surface_base + 8294400 + (mode == "descriptor" ? 32 : 0);
        rtl.cmd_valid = 1;
        rtl.eval();
        require(rtl.cmd_ready, "reader failed to admit a fresh command");
        edge(rtl);
        rtl.cmd_valid = 0;

        std::deque<uint64_t> requests;
        unsigned accepted_samples = 0, issue_count = 0, retired = 0, last_count = 0;
        unsigned reads_outstanding_at_fault = 0, sample_stall_after_fault = 0, last_stall = 0, held_report = 0;
        unsigned run = 0, longest_run = 0, cycle = 0, block_until = 0;
        bool fault_sent = false, stopped = false;
        bool held_sample = false, held_addr = false, held_reply = false, malformed_reply = false;
        uint32_t prior_data = 0;
        bool prior_last = false;
        uint64_t prior_addr = 0;

        for (cycle = 1; cycle < 3'000'000; cycle++) {
            if (read_fault && !block_until && accepted_samples == pair_words - 1) block_until = cycle + 41;
            if (clean && !block_until && accepted_samples == frame_words - 1) block_until = cycle + 41;
            rtl.sample_ready = (cycle >= block_until) && cycle % 521 < 249;
            rtl.arready = cycle % 17 != 5 && cycle % 17 != 6 && cycle % 17 != 7;
            const bool withhold_next_bank = read_fault && retired >= reads_per_pair && !block_until;
            if (!held_reply && !withhold_next_bank && !requests.empty() && cycle % 11 != 3) {
                held_reply = true;
                malformed_reply = read_fault && !fault_sent && retired == reads_per_pair;
            }
            rtl.rvalid = held_reply;
            rtl.rlast = held_reply && (!malformed_reply || mode != "rlast");
            rtl.rresp = held_reply && malformed_reply && mode == "rresp" ? 2 : 0;
            if (held_reply) {
                for (unsigned word = 0; word < 8; word++) rtl.rdata[word] = data_word(requests.front(), word);
            }
            rtl.eval();
            const unsigned control = rtl.arvalid | (rtl.arready << 1) | (rtl.rvalid << 2) | (rtl.rready << 3) |
                                     (rtl.sample_valid << 4) | (rtl.sample_last << 5) | (rtl.sample_ready << 6) |
                                     (rtl.done_valid << 7);
            events.put(static_cast<char>(control));
            if (held_addr) require(rtl.arvalid && rtl.araddr == prior_addr, "AR withdrew or changed under stall");
            held_addr = rtl.arvalid && !rtl.arready;
            prior_addr = rtl.araddr;
            if (held_sample) {
                require(rtl.sample_valid && rtl.sample_data == prior_data && rtl.sample_last == prior_last,
                        "sample withdrew or changed while stalled");
            }
            held_sample = rtl.sample_valid && !rtl.sample_ready;
            prior_data = rtl.sample_data;
            prior_last = rtl.sample_last;
            if (held_sample && rtl.sample_last) ++last_stall;
            if (fault_sent && held_sample) sample_stall_after_fault++;
            if (rtl.arvalid && rtl.arready) {
                const uint64_t address = rtl.araddr;
                require((address & 31) == 0 && address >= surface_base && address < surface_base + 12441600,
                        "native read escaped its visible I420 aperture");
                address_log.write(reinterpret_cast<const char*>(&address), sizeof(address));
                requests.push_back(address);
                issue_count++;
            }
            if (rtl.rvalid && rtl.rready) {
                if (malformed_reply) {
                    require(accepted_samples == pair_words - 1 && !rtl.sample_ready,
                            "fault did not hit with the final pair sample stalled");
                    fault_sent = true;
                    reads_outstanding_at_fault = static_cast<unsigned>(requests.size());
                }
                if (rtl.rlast) {
                    requests.pop_front();
                    retired++;
                }
                held_reply = false;
            }
            if (rtl.sample_valid && rtl.sample_ready) {
                const uint32_t sample = rtl.sample_data;
                require(sample == expected_sample(accepted_samples), "sample differed from synthetic I420 oracle");
                accepted_samples++;
                last_count += rtl.sample_last;
                require(!rtl.sample_last || accepted_samples == frame_words, "early final sample flag");
                pixels.write(reinterpret_cast<const char*>(&sample), sizeof(sample));
                longest_run = std::max(longest_run, ++run);
            } else {
                run = 0;
            }
            if (rtl.done_valid) {
                require(!rtl.sample_valid && !rtl.arvalid && requests.empty() && !held_reply,
                        "report overtook a staged sample or outstanding memory reads");
                require(rtl.done_status == expected_status && rtl.done_bytes == expected_words*4 &&
                        accepted_samples == expected_words, "report status or accepted-byte accounting differs");
                if (++held_report == 9) {
                    rtl.done_ready = 1;
                    edge(rtl);
                    require(rtl.cmd_ready && !rtl.done_valid, "report acknowledgement failed to restore idle");
                    stopped = true;
                    break;
                }
            }
            edge(rtl);
        }
        require(stopped && issue_count == retired, "reader failed to report or drain every accepted address");
        require(last_count == (clean ? 1U : 0U), "final marker count differs");
        if (clean) require(longest_run >= pair_words && issue_count == 60*68*reads_per_pair && last_stall >= 40,
                           "reader failed full-rate bank output or did not hold the last frame sample");
        if (read_fault) require(fault_sent && reads_outstanding_at_fault > 1 && sample_stall_after_fault > 0,
                                "read fault did not exercise staged sample hold and outstanding reads");
        std::cout << "RASTER_PASS mode=" << mode << " cycles=" << cycle << " issued=" << issue_count
                  << " samples=" << accepted_samples << " max_consecutive=" << longest_run << " last=" << last_count
                  << " last_stall=" << last_stall << " canceled_final_return=" << (mode == "reset-cancel")
                  << " pending_at_fault=" << reads_outstanding_at_fault << " fault_sample_stall=" << sample_stall_after_fault
                  << " status=" << expected_status << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "RASTER_FAIL " << error.what() << '\n';
        return 1;
    }
}
