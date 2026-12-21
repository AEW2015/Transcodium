    void pace(const std::vector<Picture>& frames, std::ostream& capture, unsigned repeats, unsigned fps,
              unsigned h2d_beat_cycles, unsigned output_lease_ms) {
        check(fps != 0 && h2d_beat_cycles != 0, "zero replay pacing interval");
        host_beat_cycles = h2d_beat_cycles;
        const uint64_t frame_period = 125000000 / fps;
        const unsigned pts_fps = fps == 32 ? 30 : fps;  // Preserve the r4 baseline tags at 32 Hz.
        constexpr uint64_t early_prefetch = 2000000;  // 16 ms of source availability
        constexpr uint64_t late_prefetch = 250000;    // 2 ms of source availability
        const uint64_t release_hold = uint64_t(output_lease_ms) * 125000;
        const unsigned count = frames.size() * repeats;
        const uint64_t start = codec_cycles + 250000;  // room for the first H2D fence
        const uint64_t drain_limit = start + (count + 8) * frame_period;
        std::vector<Times> timing(count);
        unsigned uploaded = 0, submitted = 0, issued = 0, fenced = 0, fetched = 0;
        unsigned overlap_upload = 0, overlap_lease = 0, admission_while_leased = 0, stale_releases = 0;
        std::optional<unsigned> lease;
        uint64_t release_at = 0;

        while (fetched < count || lease) {
            check(codec_cycles < drain_limit, "host slot replay stalled or lost a picture");
            dut.command_valid = dut.completion_pop = dut.release_valid = 0;
            if (upload && upload->fence_at != 0 && memory_cycles >= upload->fence_at) {
                timing[uploaded++].uploaded = codec_cycles;
                upload.reset();
            }

            if (lease && codec_cycles + release_hold - 2 == release_at) {
                dut.release_sequence = *lease ^ 2u;
                dut.release_valid = 1;
                dut.eval();
                check(!dut.host_release_accepted && dut.host_lease_valid, "a stale tag released a host output");
                ++stale_releases;
            }
            const bool release_now = lease && codec_cycles >= release_at;
            if (release_now) {
                dut.release_sequence = *lease;
                dut.release_valid = 1;
                dut.eval();
                check(dut.host_release_accepted, "a matching host output release was refused");
            }

            const uint64_t prefetch = uploaded & 1 ? early_prefetch : late_prefetch;
            if (uploaded < count && uploaded - submitted < 2 && !upload &&
                codec_cycles + prefetch >= start + uploaded * frame_period &&
                (uploaded == 0 || (uploaded & 1) || dut.host_lease_valid)) {
                const auto& picture = frames[uploaded % frames.size()];
                const unsigned slot = uploaded & 1;
                if (access(true, slot * SlotStride, picture.compressed.size())) {
                    timing[uploaded].upload_start = codec_cycles;
                    overlap_upload += issued > fenced;
                    overlap_lease += dut.host_lease_valid;
                    std::fill_n(ddr.begin() + OutputOffset + slot * SlotStride - 32, 65536 + 64, Guard);
                    upload = Upload{&picture, slot, 0, 0};
                }
            }
            if (submitted < uploaded && codec_cycles >= start + submitted * frame_period) {
                const auto& picture = frames[submitted % frames.size()];
                dut.sequence_id = submitted;
                dut.input_length = picture.compressed.size();
                dut.pts = uint64_t(submitted) * 90000 / pts_fps;
                dut.eval();
                if (dut.command_ready) {
                    check(timing[submitted].uploaded != 0 && submitted - fetched <= 1,
                          "descriptor entered before H2D fenced or exceeded two slots");
                    admission_while_leased += dut.host_lease_valid;
                    timing[submitted++].admitted = codec_cycles;
                    dut.command_valid = 1;
                    dut.eval();
                }
            }
            if (dut.descriptor_issued) {
                check(issued < submitted, "codec accepted an unposted host descriptor");
                timing[issued++].issued = codec_cycles;
            }
            if (dut.codec_result_valid) {
                check(fenced < issued && dut.codec_result_sequence == fenced, "codec fenced results out of order");
                const unsigned slot = fenced & 1;
                const auto output = OutputOffset + slot * SlotStride;
                const auto& picture = frames[fenced % frames.size()];
                check(std::none_of(replies.begin(), replies.end(), [](const Reply& reply) { return reply.id == 3; }) &&
                      (!aw || aw->id != 3), "codec result preceded its output B fence");
                check(std::equal(picture.scaled.begin(), picture.scaled.end(), ddr.begin() + HdOffset + slot * SlotStride),
                      "four-worker scoped NV12 surface changed");
                check(guarded(output - 32, 32) && guarded(output + picture.expected.size(), 32),
                      "AV1 output wrote past its exact bytes");
                timing[fenced++].fenced = codec_cycles;
            }
            const bool pop = dut.result_valid && !lease;
            if (pop) {
                const auto& picture = frames[fetched % frames.size()];
                check(fetched < fenced && dut.result_sequence == fetched && dut.status == 0 &&
                      dut.result_pts == uint64_t(fetched) * 90000 / pts_fps && dut.keyframe == (fetched % 3 == 0) &&
                      dut.output_length == picture.expected.size(), "host completion changed or reordered");
                check(!access(false, OutputOffset + (fetched & 1) * SlotStride, 4),
                      "host could fetch before popping the fenced result");
                dut.completion_pop = 1;
            }
            check(!dut.recovery_required, "healthy host slot replay requested recovery");
            step();
            if (release_now) {
                check(!dut.host_lease_valid, "host lease survived the matching release");
                lease.reset();
            }
            if (pop) {
                const auto& picture = frames[fetched % frames.size()];
                const unsigned slot = fetched & 1;
                const uint64_t base = OutputOffset + slot * SlotStride;
                check(access(false, base, picture.expected.size()) &&
                      !access(false, OutputOffset + (slot ^ 1) * SlotStride, 4) &&
                      !access(true, slot * SlotStride, 4), "the host memory window did not follow the held tag");
                check(std::equal(picture.expected.begin(), picture.expected.end(), ddr.begin() + base),
                      "host fetched bytes different from the fixture AV1 oracle");
                capture.write(reinterpret_cast<const char*>(ddr.data() + base), picture.expected.size());
                check(capture.good(), "could not retain exact host fetch");
                timing[fetched].fetched = codec_cycles;
                lease = fetched++;
                release_at = codec_cycles + release_hold;
            }
        }
        wait_for([this] { return dut.quiesced; }, "host slot final drain");
        check(issued == count && fenced == count && fetched == count && uploaded == count &&
              reads.empty() && replies.empty() && !aw && !w && dut.slot_free == 3,
              "work or DDR ownership remained after the final host release");
        for (unsigned frame = 0; frame < count; ++frame) {
            const auto& times = timing[frame];
            std::cout << "picture=" << frame << " arrival=" << start + frame * frame_period
                      << " upload_start=" << times.upload_start << " upload_fence=" << times.uploaded
                      << " admitted=" << times.admitted << " issued=" << times.issued
                      << " fenced=" << times.fenced << " fetched=" << times.fetched << '\n';
        }
        std::cout << "HOST_SLOT_PASS pictures=" << count << " upload_while_codec_active=" << overlap_upload
                  << " upload_while_output_leased=" << overlap_lease
                  << " admission_while_output_leased=" << admission_while_leased
                  << " stale_releases=" << stale_releases << '\n';
        check(overlap_upload && overlap_lease && admission_while_leased && stale_releases == count,
              "the run missed a required host overlap case");
    }

private:
    static constexpr uint64_t SlotStride = 0x400000;
    struct Times { uint64_t upload_start = 0, uploaded = 0, admitted = 0, issued = 0, fenced = 0, fetched = 0; };
    struct Upload { const Picture* picture; unsigned slot; unsigned sent; uint64_t fence_at; };
    std::optional<Upload> upload;
    unsigned host_beat_cycles = 4;

    bool access(bool writing, uint64_t address, unsigned bytes) {
        dut.host_access_write = writing;
        dut.host_access_address = DdrBase + address;
        dut.host_access_bytes = bytes;
        dut.eval();
        return dut.host_access_allowed;
    }

    void host_memory_edge() {
        if (!upload || upload->fence_at != 0 || memory_cycles % host_beat_cycles != 0)
            return;
        auto& in = *upload;
        check((dut.slot_free & (1u << in.slot)) != 0, "H2D would overwrite a live codec input");
        const auto& packet = in.picture->compressed;
        const unsigned bytes = std::min<unsigned>(32, packet.size() - in.sent);
        std::copy_n(packet.begin() + in.sent, bytes, ddr.begin() + in.slot * SlotStride + in.sent);
        in.sent += bytes;
        if (in.sent == packet.size())
            in.fence_at = memory_cycles + 16;
    }
