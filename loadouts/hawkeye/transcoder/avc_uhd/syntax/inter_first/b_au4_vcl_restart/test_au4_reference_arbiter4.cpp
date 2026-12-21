#include "Vavc_uhd_packed_reference_arbiter4.h"

#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <stdexcept>

namespace {
void require(bool valid, const char* message) {
    if (!valid) throw std::runtime_error(message);
}

struct Read {
    unsigned lane;
    uint32_t address;
    unsigned handle;
};

struct Harness {
    Vavc_uhd_packed_reference_arbiter4 dut;
    std::deque<Read> pending;
    std::array<unsigned, 4> outstanding{}, issued{};
    unsigned commands = 0, responses = 0, peak = 0, paired = 0, paired_full = 0;

    Harness() { reset(); }

    void tick() {
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

    void reset() {
        dut.reset = 1;
        dut.picture_start_valid = 0;
        dut.picture_complete_ready = 0;
        dut.slice_done = 0;
        dut.client_read_valid = 0;
        dut.ddr_read_ready = 0;
        dut.ddr_response_valid = 0;
        dut.ddr_response_error = 0;
        dut.client_response_ready = 0;
        tick();
        dut.reset = 0;
        dut.eval();
        pending.clear();
        outstanding = {};
        require(dut.outstanding_reads == 0 && !dut.fault && dut.picture_start_ready &&
                !dut.picture_complete_valid, "reset did not discard tags and publication state");
    }

    void start(unsigned assigned) {
        require(dut.picture_start_ready, "new picture not accepted after reset or completion");
        dut.picture_slice_mask = assigned;
        dut.picture_start_valid = 1;
        tick();
        dut.picture_start_valid = 0;
        dut.eval();
        require(!dut.picture_start_ready && !dut.picture_complete_valid, "unexpected start/publication handshake");
    }

    uint32_t address(unsigned lane) const { return ((lane + 1) << 24) | ((issued[lane] + 1) * 32); }
    static unsigned handle(unsigned lane) { return 0x3210 + lane; }

    void assign_candidates(unsigned mask) {
        dut.client_read_valid = mask;
        dut.client_read_handle = 0;
        for (unsigned index = 0; index < 4; ++index) {
            dut.client_read_address[index] = address(index);
            dut.client_read_handle |= uint64_t(handle(index)) << (16 * index);
        }
    }

    void response(bool valid, bool error = false) {
        dut.ddr_response_valid = valid;
        dut.ddr_response_error = error;
        const uint32_t start = pending.empty() ? 0xdead3232 : pending.front().address;
        for (unsigned word = 0; word < 8; ++word) dut.ddr_response_data[word] = start ^ (word * 0x01020304);
    }

    int step(unsigned request_mask, bool command_ready, bool result_valid, unsigned result_ready) {
        assign_candidates(request_mask);
        dut.ddr_read_ready = command_ready;
        response(result_valid);
        dut.client_response_ready = result_ready;
        dut.eval();

        const auto full_before = pending.size() == 16;
        const unsigned grant = dut.client_read_ready & dut.client_read_valid;
        const bool response_taken = dut.ddr_response_valid && dut.ddr_response_ready;
        require(response_taken == (result_valid && !pending.empty() && (result_ready & (1u << pending.front().lane))),
                "destination backpressure did not control the ordered response");
        require((grant == 0 || (grant & (grant - 1)) == 0) &&
                bool(grant) == (dut.ddr_read_valid && dut.ddr_read_ready),
                "client and DDR command handshakes differ");
        if (dut.ddr_response_valid) {
            require(!pending.empty() && dut.client_response_valid == (1u << pending.front().lane) &&
                    dut.client_response_error == 0, "DDR returned to the wrong lane");
            for (unsigned word = 0; word < 8; ++word)
                require(dut.client_response_data[word] == (pending.front().address ^ (word * 0x01020304)),
                        "response payload changed at a lane boundary");
        } else require(dut.client_response_valid == 0, "client received an unissued beat");

        if (response_taken) {
            const auto beat = pending.front();
            pending.pop_front();
            --outstanding[beat.lane];
            ++responses;
        }
        int selected = -1;
        if (grant) {
            unsigned lane = 0;
            while (grant != (1u << lane)) ++lane;
            selected = int(lane);
            require(dut.ddr_read_address == address(lane) && dut.ddr_read_handle == handle(lane),
                    "DDR command payload selected the wrong lane");
            require(outstanding[lane] < 4, "lane exceeded its four credits");
            pending.push_back({lane, address(lane), handle(lane)});
            ++outstanding[lane];
            ++issued[lane];
            ++commands;
            if (response_taken) {
                ++paired;
                if (full_before) ++paired_full;
            }
        }
        if (pending.size() > peak) peak = unsigned(pending.size());
        tick();
        require(dut.outstanding_reads == pending.size() && pending.size() <= 16 && !dut.fault,
                "credit FIFO occupancy differs from the independent scoreboard");
        return selected;
    }
};

void transaction_check() {
    Harness test;
    test.start(15);
    // Hold lane 2's first offer. A newly eligible earlier lane cannot preempt it.
    require(test.step(4, false, false, 15) < 0 && test.dut.ddr_read_valid &&
            test.dut.ddr_read_address == test.address(2), "first stalled command absent");
    require(test.step(5, false, false, 15) < 0 && test.dut.ddr_read_valid &&
            test.dut.ddr_read_address == test.address(2), "stalled grant was preempted");
    require(test.step(15, true, false, 15) == 2, "held command did not retire first");
    for (unsigned i = 0; i < 15; ++i)
        require(test.step(15, true, false, 15) == int((3 + i) % 4), "round robin starved a continuously-ready client");
    require(test.pending.size() == 16 && test.peak == 16, "full global FIFO not exercised");
    require(test.step(15, true, true, 11) < 0 && test.pending.size() == 16, "stalled lane head leaked a credit");
    for (unsigned i = 0; i < 80; ++i)
        require(test.step(15, true, true, 15) == int((2 + i) % 4) && test.pending.size() == 16,
                "simultaneous full-FIFO retire and new read lost the round-robin position");

    // Keep client offers valid with mixed command and return backpressure.
    unsigned pattern = 0x241592bd;
    for (unsigned i = 0; i < 4096; ++i) {
        pattern ^= pattern << 13;
        pattern ^= pattern >> 17;
        pattern ^= pattern << 5;
        const bool have_return = !test.pending.empty() && (pattern & 5) != 0;
        test.step(15, (pattern & 2) != 0, have_return, (pattern >> 8) & 15);
    }
    // Retire a held DDR offer before the producers remove their valid bits.
    test.step(15, true, !test.pending.empty(), 15);

    test.dut.slice_done = 7;
    test.step(0, true, false, 15);
    require(!test.dut.picture_complete_valid, "publication ignored the fourth slice");
    test.dut.slice_done = 8;
    test.step(0, true, false, 15);
    while (!test.pending.empty()) {
        require(!test.dut.picture_complete_valid, "publication preceded the last ordered response");
        test.step(0, true, true, 15);
    }
    require(test.dut.picture_complete_valid && test.commands == test.responses && test.paired_full >= 80,
            "drained picture was not published or no full-FIFO refill occurred");
    test.response(false);
    test.dut.slice_done = 0;
    test.tick();
    require(test.dut.picture_complete_valid, "publication valid dropped under backpressure");
    test.dut.picture_complete_ready = 1;
    test.tick();
    require(test.dut.picture_start_ready && !test.dut.picture_complete_valid, "picture handshake did not return to idle");
    std::cout << "REFERENCE_ARBITER_EXACT commands=" << test.commands << " responses=" << test.responses
              << " peak=" << test.peak << " paired=" << test.paired << " paired_full=" << test.paired_full << '\n';
}

void fault_check() {
    Harness test;
    test.response(true);
    test.dut.eval();
    require(test.dut.ddr_response_ready && test.dut.client_response_valid == 0, "stray DDR beat leaked to a client");
    test.tick();
    require(test.dut.fault && !test.dut.picture_start_ready, "stray beat did not latch fault");

    test.reset();
    test.start(3);
    require(test.step(1, true, false, 15) == 0 && test.step(2, true, false, 15) == 1,
            "two fault-test reads not accepted");
    test.response(true, true);
    test.dut.client_response_ready = 14;
    test.dut.eval();
    require(!test.dut.ddr_response_ready && test.dut.client_response_valid == 1 && test.dut.client_response_error == 1,
            "malformed response lost the owning lane under stall");
    test.tick();
    require(test.dut.fault && test.dut.outstanding_reads == 2, "malformed stalled response did not latch the fault");
    test.dut.client_response_ready = 15;
    test.tick();
    test.pending.pop_front();
    test.response(true);
    test.dut.eval();
    require(test.dut.ddr_response_ready && test.dut.client_response_valid == 2 && !test.dut.client_response_error,
            "faulted lane prevented other accepted reads from draining");
    test.tick();
    test.response(false);
    test.assign_candidates(15);
    test.dut.ddr_read_ready = 1;
    test.dut.slice_done = 15;
    test.tick();
    require(test.dut.fault && test.dut.outstanding_reads == 0 && !test.dut.ddr_read_valid &&
            !test.dut.picture_complete_valid && !test.dut.picture_start_ready,
            "faulted picture accepted further commands or published a raster");

    test.reset();
    test.start(8);
    require(test.step(15, true, false, 15) == 3, "unassigned slice issued a command");
    test.reset();
    test.start(2);
    require(test.step(15, true, false, 15) == 1, "reset leaked a prior grant or assignment");
    test.step(0, true, true, 15);
    test.dut.slice_done = 2;
    test.step(0, true, false, 15);
    require(test.dut.picture_complete_valid, "single assigned lane did not complete after reset");
    std::cout << "REFERENCE_ARBITER_FAULTS stray=1 malformed=1 drained=1 reset=1\n";
}
}

int main() try {
    transaction_check();
    fault_check();
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
