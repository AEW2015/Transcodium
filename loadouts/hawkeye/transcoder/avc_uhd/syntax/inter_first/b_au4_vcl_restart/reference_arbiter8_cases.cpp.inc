constexpr unsigned all_lanes = 0xff;

void barrier_check() {
    Harness test;
    test.start(all_lanes);
    require(test.step(0x80, false, false, all_lanes) < 0 && test.dut.ddr_read_valid,
            "lane seven did not present a held command");
    test.dut.slice_done = all_lanes;
    test.step(0x80, false, false, all_lanes);
    require(!test.dut.picture_complete_valid && test.pending.empty(),
            "the barrier published with a held command outside the FIFO");
    require(test.step(0x80, true, false, all_lanes) == 7 && !test.dut.picture_complete_valid,
            "the prior held command was lost when the final slice finished");
    test.step(0, true, true, 0x7f);
    require(!test.dut.picture_complete_valid && test.dut.outstanding_reads == 1,
            "a backpressured final response did not block publication");
    test.step(0, true, true, all_lanes);
    require(test.dut.picture_complete_valid, "the final response did not permit publication");
    test.response(false);
    for (unsigned cycle = 0; cycle < 4; ++cycle) {
        test.tick();
        require(test.dut.picture_complete_valid && !test.dut.picture_start_ready,
                "blocked publication did not hold its transaction state");
    }
    test.dut.picture_complete_ready = 1;
    test.tick();
    require(test.dut.picture_start_ready && !test.dut.picture_complete_valid,
            "publication handshake did not release the active picture");

    test.dut.picture_complete_ready = 0;
    test.dut.slice_done = 0;
    test.start(0x80);
    require(test.step(0x7f, true, false, all_lanes) < 0, "unassigned lanes reached the next picture's DDR port");
    test.dut.slice_done = 0x7f;
    test.step(0, true, false, all_lanes);
    require(!test.dut.picture_complete_valid, "unassigned lanes completed the assigned slice");
    test.dut.slice_done = 0x80;
    test.step(0, true, false, all_lanes);
    require(test.dut.picture_complete_valid, "the restricted slice mask did not publish");
    std::cout << "REFERENCE_ARBITER_BARRIER held_command=1 final_response_stall=1 held_publication=4 subset=1\n";
}

void transaction_check() {
    Harness balanced;
    balanced.start(all_lanes);
    const unsigned all_ready[] = {0, 4, 1, 5, 2, 6, 3, 7};
    for (unsigned i = 0; i < 64; ++i)
        require(balanced.step(all_lanes, true, !balanced.pending.empty(), all_lanes) == int(all_ready[i % 8]),
                "continuously ready lanes lost their turn");
    Harness sparse;
    sparse.start(all_lanes);
    const unsigned sparse_ready[] = {0, 4, 0, 5, 0, 6, 0, 7};
    for (unsigned i = 0; i < 64; ++i)
        require(sparse.step(0xf1, true, !sparse.pending.empty(), all_lanes) == int(sparse_ready[i % 8]),
                "a sparse group stalled arbitration in the other group");

    Harness test;
    test.start(all_lanes);
    require(test.step(0x40, false, false, all_lanes) < 0 && test.dut.ddr_read_valid &&
            test.dut.ddr_read_address == test.address(6), "first high-group stalled command absent");
    require(test.step(0x41, false, false, all_lanes) < 0 && test.dut.ddr_read_valid &&
            test.dut.ddr_read_address == test.address(6), "a newly eligible group preempted a held command");
    require(test.step(all_lanes, true, false, all_lanes) == 6, "held command did not retire first");
    for (unsigned i = 0; i < 31; ++i) {
        const unsigned expected = i % 2 ? (4 | ((3 + i / 2) % 4)) : i / 2 % 4;
        require(test.step(all_lanes, true, false, all_lanes) == int(expected), "group pointer changed outside its turn");
    }
    require(test.pending.size() == 32 && test.peak == 32, "all 32 ordered credits were not outstanding");
    require(test.step(all_lanes, true, true, 0xbf) < 0 && test.pending.size() == 32,
            "lane six response stall freed a credit at full occupancy");
    for (unsigned i = 0; i < 160; ++i) {
        const int lane = int(test.pending.front().lane);
        require(test.step(all_lanes, true, true, all_lanes) == lane && test.pending.size() == 32,
                "full-FIFO response and refill did not reuse the exact lane's credit");
    }

    bool held_response = false;
    unsigned pattern = 0x241592bd;
    for (unsigned i = 0; i < 4096; ++i) {
        pattern ^= pattern << 13;
        pattern ^= pattern >> 17;
        pattern ^= pattern << 5;
        const bool have_return = held_response || (!test.pending.empty() && (pattern & 5) != 0);
        const unsigned previous_responses = test.responses;
        test.step(all_lanes, (pattern & 2) != 0, have_return, (pattern >> 8) & all_lanes);
        held_response = have_return && previous_responses == test.responses;
    }
    test.step(all_lanes, true, !test.pending.empty(), all_lanes);
    test.dut.slice_done = 0x7f;
    while (test.pending.size() > 3) {
        test.step(0, true, true, all_lanes);
        require(!test.dut.picture_complete_valid, "publication ignored the unfinished eighth slice");
    }
    require(test.pending.size() == 3, "completion test did not retain ordered responses after the eighth slice");
    test.dut.slice_done = 0x80;
    while (!test.pending.empty()) {
        require(!test.dut.picture_complete_valid, "all slice-done bits published before the response FIFO drained");
        test.step(0, true, true, all_lanes);
    }
    require(test.dut.picture_complete_valid && test.commands == test.responses && test.paired_full >= 160 &&
            test.stalled_commands && test.stalled_returns, "ordered test did not drain or exercise stalls and refills");
    std::cout << "REFERENCE_ARBITER_EXACT commands=" << test.commands << " responses=" << test.responses
              << " peak=" << test.peak << " paired=" << test.paired << " paired_full=" << test.paired_full
              << " stalled_commands=" << test.stalled_commands << " stalled_returns=" << test.stalled_returns
              << " symmetric_fairness=64 asymmetric_fairness=64\n";
    barrier_check();
}

void fault_check() {
    Harness test;
    test.response(true);
    test.dut.eval();
    require(test.dut.ddr_response_ready && test.dut.client_response_valid == 0 && test.dut.client_response_error == 0,
            "stray DDR beat leaked to a slice");
    test.tick();
    require(test.dut.fault && !test.dut.picture_start_ready, "stray beat did not latch a fault");

    test.reset();
    test.start(all_lanes);
    require(test.step(0x80, true, false, all_lanes) == 7 && test.step(1, false, false, all_lanes) < 0 && test.held,
            "failed to accept the high-lane tag and hold the low-group command");
    test.response(true, true);
    test.dut.client_response_ready = 0x7f;
    test.dut.eval();
    require(!test.dut.ddr_response_ready && test.dut.client_response_valid == 0x80 && test.dut.client_response_error == 0x80,
            "bad response lost its high-lane tag under stall");
    test.tick();
    require(test.dut.fault && test.dut.outstanding_reads == 1 && test.dut.ddr_read_valid &&
            test.dut.ddr_read_address == test.held_address && test.dut.ddr_read_handle == test.held_handle,
            "a bad response dropped the prior held command or a queued tag");
    test.dut.client_response_ready = all_lanes;
    test.dut.ddr_read_ready = 1;
    test.dut.eval();
    require(test.dut.ddr_response_ready && test.dut.client_read_ready == 1,
            "the stalled error and previously offered DDR command did not drain together");
    test.tick();
    test.pending.pop_front();
    test.pending.push_back({0, test.held_address, test.held_handle});
    require(test.dut.outstanding_reads == 1 && !test.dut.ddr_read_valid, "faulted arbiter issued a new command");
    test.response(true);
    test.dut.eval();
    require(test.dut.ddr_response_ready && test.dut.client_response_valid == 1 && !test.dut.client_response_error,
            "faulted high lane prevented the accepted low lane from draining");
    test.tick();
    test.response(false);
    test.dut.slice_done = all_lanes;
    test.tick();
    require(test.dut.fault && test.dut.outstanding_reads == 0 && !test.dut.picture_complete_valid &&
            !test.dut.picture_start_ready, "the faulted picture published after draining");

    test.reset();
    test.start(0x80);
    require(test.step(all_lanes, true, false, all_lanes) == 7, "reset leaked an old grant");
    test.reset();
    test.start(2);
    require(test.step(all_lanes, true, false, all_lanes) == 1, "reset leaked a queued tag or assigned lane");
    test.step(0, true, true, all_lanes);
    test.dut.slice_done = 2;
    test.step(0, true, false, all_lanes);
    require(test.dut.picture_complete_valid, "single assigned lane did not complete after reset");
    std::cout << "REFERENCE_ARBITER_FAULTS stray=1 bad_high_lane=1 accepted_held_after_fault=1 drained=1 reset=1\n";
}
