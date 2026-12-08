// Included into the existing DDR persona testbench's Test class.
void paced(const std::vector<Picture>& frames, std::ostream& capture) {
    constexpr uint64_t Interval = 3'906'250;     // 32 fps at 125 MHz
    constexpr uint64_t Deadline = 6'250'000;     // 50 ms from scheduled release
    constexpr uint64_t Hold = 200'000;            // 1.6 ms before releasing an output
    constexpr unsigned Repetitions = 2;
    constexpr unsigned Count = 6 * Repetitions;
    struct Job {
        uint64_t arrival = 0, admitted = 0, decode = 0, coding_unit = 0, complete = 0, release = 0;
    };
    std::vector<Job> jobs(Count);
    std::array<std::optional<unsigned>, 2> occupied;
    std::optional<unsigned> check_stale;
    unsigned admitted = 0, completed = 0, released = 0, arrived = 0, peak_backlog = 0;
    unsigned late = 0;
    uint64_t worst_gap = 0;
    unsigned overlap = 0;
    for (unsigned i = 0; i < Count; ++i) jobs[i].arrival = codec_cycles + i * Interval;
    const uint64_t limit = jobs.back().arrival + 3 * Deadline;

    while (released < Count && codec_cycles < limit) {
        if (check_stale) {
            check((dut.lease_mask & (1u << *check_stale)) != 0, "stale same-slot release freed PCM output");
            check_stale.reset();
        }
        while (arrived < Count && jobs[arrived].arrival <= codec_cycles) ++arrived;
        peak_backlog = std::max(peak_backlog, arrived - completed);
        dut.command_valid = dut.release_valid = 0;

        if (dut.result_valid) {
            check(completed < admitted, "PCM completion without descriptor");
            const unsigned index = completed++;
            const unsigned slot = index & 1;
            Job& job = jobs[index];
            const auto& expected = frames[index % frames.size()];
            const uint64_t output = pcm_output(slot);
            const uint64_t hd = HdOffset + slot * 0x400000;
            check(dut.result_sequence == index + 2 && dut.status == 0 && dut.keyframe &&
                  dut.output_length == expected.expected.size() && !dut.recovery_required,
                  "PCM completion tag, status or size changed");
            const auto owns_output = [output](uint64_t offset) {
                return offset >= output && offset < output + OutputCapacity;
            };
            check(std::none_of(replies.begin(), replies.end(),
                               [&](const Reply& reply) { return owns_output(reply.offset); }) &&
                  (!aw || !owns_output(aw->offset)), "PCM result escaped the owning write fence");
            check(std::equal(expected.scaled.begin(), expected.scaled.end(), ddr.begin() + hd) &&
                  guarded(hd + HdSize, 64), "overlapping decode changed scaled pixels");
            check(std::equal(expected.expected.begin(), expected.expected.end(), ddr.begin() + output) &&
                  guarded(output - 64, 64) && guarded(output + dut.output_length, 64),
                  "overlapping PCM output or its guard differs");
            capture.write(reinterpret_cast<char*>(ddr.data() + output), dut.output_length);
            check(capture.good(), "PCM paced capture failed");
            job.complete = codec_cycles;
            job.release = job.complete + Hold;
            worst_gap = index ? std::max(worst_gap, job.complete - jobs[index - 1].complete) : 0;
            late += job.complete - job.arrival > Deadline;
            dut.release_valid = 1;
            dut.release_sequence = index + 4;  // Same slot, different generation-local sequence.
            check_stale = slot;
        } else if (released < completed && jobs[released].release <= codec_cycles) {
            dut.release_valid = 1;
            dut.release_sequence = released + 2;
            occupied[released & 1].reset();
            ++released;
        }

        if (admitted < arrived && !occupied[admitted & 1]) {
            const unsigned slot = admitted & 1;
            const auto& frame = frames[admitted % frames.size()];
            dut.sequence_id = admitted + 2;
            dut.input_length = frame.compressed.size();
            dut.force_keyframe = dut.use_wrong_address = 0;
            dut.eval();
            if (dut.command_ready) {
                const uint64_t input = slot * 0x400000;
                const uint64_t hd = HdOffset + slot * 0x400000;
                const uint64_t output = pcm_output(slot);
                check(frame.compressed.size() <= 0x3fff80, "input exceeds the leased compressed slot");
                std::copy(frame.compressed.begin(), frame.compressed.end(), ddr.begin() + input);
                std::fill_n(ddr.begin() + hd, HdSize + 64, Guard);
                std::fill_n(ddr.begin() + output - 64, OutputCapacity + 128, Guard);
                jobs[admitted].admitted = codec_cycles;
                first_hd_request[slot] = 0;
                observed_decode[slot] = 0;
                occupied[slot] = admitted;
                dut.command_valid = 1;
                ++admitted;
            }
        }
        if (dut.decode_trigger) observed_decode[dut.decode_slot] = codec_cycles;
        step();
        for (unsigned slot = 0; slot < occupied.size(); ++slot) {
            if (!occupied[slot]) continue;
            auto& job = jobs[*occupied[slot]];
            if (!job.decode && observed_decode[slot]) job.decode = observed_decode[slot];
            if (!job.coding_unit && first_hd_request[slot]) job.coding_unit = first_hd_request[slot];
        }
    }

    check(admitted == Count && completed == Count && released == Count &&
          dut.quiesced && reads.empty() && replies.empty() && !aw && !w, "paced run left jobs or DDR debt");
    for (unsigned i = 0; i < Count; ++i) {
        const Job& job = jobs[i];
        check(job.decode >= job.admitted && job.coding_unit >= job.decode &&
              job.complete >= job.coding_unit, "missing paced stage boundary");
        overlap += i && job.decode < jobs[i - 1].complete;
        std::cout << "frame=" << i << " arrival=" << job.arrival << " admitted=" << job.admitted
                  << " decode=" << job.decode << " coding_unit=" << job.coding_unit
                  << " fence=" << job.complete << " release_due=" << job.release << '\n';
    }
    std::cout << "PCM_PACED_PASS frames=" << Count << " late=" << late << " peak_backlog=" << peak_backlog
              << " worst_completion_gap_cycles=" << worst_gap << " overlapped_successors=" << overlap
              << " stale_release_checks=" << Count << '\n';
}
