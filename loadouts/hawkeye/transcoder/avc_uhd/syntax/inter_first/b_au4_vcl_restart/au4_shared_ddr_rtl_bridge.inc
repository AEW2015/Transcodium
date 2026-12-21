// Included into the co-simulation Fabric class. DDR scheduling stays in the
// host; the Verilated arbiter owns all client grants, return tags and publication.
Vavc_uhd_packed_reference_arbiter4 rtl{"reference_arbiter"};
const std::vector<uint8_t>* reference_surface = nullptr;

void tick_arbiter() {
    rtl.clk = 1;
    rtl.eval();
    rtl.clk = 0;
    rtl.eval();
}

void initialize_arbiter() {
    rtl.clk = 0;
    rtl.reset = 1;
    rtl.picture_start_valid = 0;
    rtl.picture_complete_ready = 0;
    rtl.slice_done = 0;
    rtl.client_read_valid = 0;
    rtl.client_response_ready = 0;
    rtl.ddr_response_valid = 0;
    rtl.ddr_response_error = 0;
    rtl.ddr_read_ready = 0;
    tick_arbiter();
    rtl.reset = 0;
    rtl.picture_slice_mask = 15;
    rtl.picture_start_valid = 1;
    rtl.eval();
    check(rtl.picture_start_ready, "RTL arbiter did not accept the initial four-slice picture");
    tick_arbiter();
    rtl.picture_start_valid = 0;
}

bool commit_memory() {
    check(reference_surface != nullptr && rtl.outstanding_reads == fifo.size() && !rtl.fault,
          "RTL arbiter lost correspondence with the external DDR command queue");
    const bool live = std::any_of(lanes.begin(), lanes.end(), [](const Lane& lane) { return lane.pause != Pause::done; });
    const bool command_open = !ordered || cycle % 7 >= 2;
    const bool return_open = !ordered || cycle % 17 != 0;
    rtl.slice_done = 0;
    rtl.client_read_valid = 0;
    rtl.client_read_handle = 0;
    rtl.client_response_ready = 0;
    for (unsigned index = 0; index < lane_count; ++index) {
        Lane& lane = lanes[index];
        lane.decision = {};
        const bool intent = lane.pause == Pause::intent;
        const bool offering = intent && lane.intent.valid;
        check(!lane.held || (offering && lane.stalled_offer == lane.intent.offer),
              "held live RTL lane changed its command before grant");
        check(!offering || lane.intent.has_credit == (lane.outstanding < lane_credit),
              "live lane credit disagrees with the external command queue");
        rtl.slice_done |= unsigned(lane.pause == Pause::done) << index;
        rtl.client_read_valid |= unsigned(offering) << index;
        rtl.client_read_address[index] = lane.intent.offer.offset;
        rtl.client_read_handle |= uint64_t(lane.intent.offer.handle) << (16 * index);
        rtl.client_response_ready |= unsigned(intent && lane.intent.response_ready) << index;
    }

    const bool due = !fifo.empty() && cycle >= fifo.front().due;
    rtl.ddr_read_ready = command_open;
    rtl.ddr_response_valid = due && return_open;
    rtl.ddr_response_error = 0;
    if (rtl.ddr_response_valid) {
        const size_t base = fifo.front().offer.offset;
        check(base + 32 <= reference_surface->size(), "RTL arbiter command escaped the original AU0 reference");
        for (unsigned word = 0; word < 8; ++word) {
            rtl.ddr_response_data[word] = 0;
            for (unsigned byte = 0; byte < 4; ++byte)
                rtl.ddr_response_data[word] |= uint32_t((*reference_surface)[base + 4 * word + byte]) << (8 * byte);
        }
    }
    rtl.eval();
    check(!live || !rtl.picture_complete_valid, "RTL arbiter published while a slice was still running");

    const unsigned valid_response = rtl.client_response_valid;
    if (due && !return_open) ++return_closed;
    if (rtl.ddr_response_valid) {
        const auto& head = fifo.front();
        check(valid_response == (1u << head.lane) && !rtl.client_response_error, "RTL return selected the wrong lane or error tag");
        if (!rtl.ddr_response_ready) ++due_head_wait;
        else {
            Lane& lane = lanes[head.lane];
            check(lane.returned == head.sequence && lane.outstanding > 0 && lane.pause == Pause::intent &&
                  lane.intent.response_ready, "RTL accepted a return outside its destination's live credit");
            lane.decision.response = true;
            lane.decision.offset = head.offer.offset;
            for (unsigned word = 0; word < 8; ++word) {
                lane.decision.data[word] = rtl.client_response_data[word];
                check(lane.decision.data[word] == rtl.ddr_response_data[word], "RTL changed the original DDR data beat");
            }
            ++lane.returned;
            --lane.outstanding;
            ++return_beats;
            fifo.pop_front();
        }
    } else check(!valid_response, "RTL forwarded a response on a closed return port");

    const unsigned grant = rtl.client_read_ready & rtl.client_read_valid;
    if (rtl.ddr_read_valid && !command_open) ++command_closed;
    if (rtl.ddr_read_valid && rtl.ddr_read_ready) {
        check(grant && (grant & (grant - 1)) == 0, "RTL DDR command lacked a unique client handshake");
        const unsigned index = unsigned(__builtin_ctz(grant));
        Lane& lane = lanes[index];
        check(lane.pause == Pause::intent && lane.intent.valid && lane.outstanding < lane_credit &&
              rtl.ddr_read_address == lane.intent.offer.offset && rtl.ddr_read_handle == lane.intent.offer.handle,
              "RTL shared command changed its selected client payload or exceeded credits");
        const uint64_t latency = ordered ? 9 + cycle % 5 : 1;
        lane.decision.grant = true;
        fifo.push_back({index, lane.issued, cycle + latency, lane.intent.offer});
        ++lane.issued;
        ++lane.outstanding;
        lane.peak = std::max(lane.peak, lane.outstanding);
        ++command_beats;
    } else check(!grant, "RTL client handshake escaped DDR backpressure");

    for (Lane& lane : lanes) {
        lane.held = lane.pause == Pause::intent && lane.intent.valid && !lane.decision.grant;
        if (lane.held) {
            lane.stalled_offer = lane.intent.offer;
            ++lane.waited;
        }
    }
    peak = std::max(peak, unsigned(fifo.size()));
    ++occupancy.at(fifo.size());
    tick_arbiter();
    check(rtl.outstanding_reads == fifo.size() && !rtl.fault, "RTL credit state differs from sampled external DDR handshakes");
    if (!live)
        check(rtl.picture_complete_valid && fifo.empty(), "RTL barrier did not publish after all four slice terminals and return drain");
    else check(!rtl.picture_complete_valid, "RTL barrier published despite an active slice");
    return live;
}
