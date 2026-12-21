"""Extend the live motion driver with original inter syntax and reconstructed pixels."""

from stage_mvd_driver import stage as stage_mvd_driver
from stage_mvd_replay import change


FIELDS = r"""    std::vector<uint8_t> tail;
    unsigned cbp, final_qp, transform;
    int delta, cb_offset, cr_offset;
    std::array<unsigned, 3> cbp_state{}, transform_state{}, qp_state{}, residual_state{}, end_state{};
    std::array<uint8_t, 384> reconstructed{};
    std::array<uint8_t, 64> luma_weights{};
    std::array<uint8_t, 16> cb_weights{}, cr_weights{};
    struct Block {
        unsigned coded;
        uint64_t mask;
        std::array<int, 64> levels;
    };
    std::array<Block, 14> blocks{};
"""

READ = r"""    auto read_bytes = [&input](auto& destination) {
        std::string hex;
        input >> hex;
        check(bool(input) && hex.size() == 2 * destination.size(), "invalid private byte array");
        for (unsigned i = 0; i < destination.size(); ++i)
            destination[i] = (nibble(hex[2*i]) << 4) | nibble(hex[2*i+1]);
    };
    unsigned tail_bytes;
    input >> tail_bytes >> test_case.cbp >> test_case.transform >> test_case.final_qp >> test_case.delta
          >> test_case.cb_offset >> test_case.cr_offset;
    check(bool(input) && tail_bytes > 0 && tail_bytes < 16, "invalid native inter continuation");
    test_case.tail.resize(tail_bytes);
    for (auto* stage : {&test_case.cbp_state, &test_case.transform_state, &test_case.qp_state,
                        &test_case.residual_state, &test_case.end_state})
        for (auto& value : *stage) input >> value;
    read_bytes(test_case.tail);
    read_bytes(test_case.luma_weights);
    read_bytes(test_case.cb_weights);
    read_bytes(test_case.cr_weights);
    read_bytes(test_case.reconstructed);
    for (auto& block : test_case.blocks) {
        input >> block.coded >> block.mask;
        for (auto& level : block.levels) input >> level;
    }
    check(bool(input), "incomplete native inter syntax or reconstruction reference");
"""

SET_WEIGHTS = r"""        auto drive_weights = [](auto& signal, const auto& weights) {
            for (unsigned i = 0; i < weights.size(); i += 4)
                signal[i/4] = uint32_t(weights[i]) | (uint32_t(weights[i+1]) << 8) |
                              (uint32_t(weights[i+2]) << 16) | (uint32_t(weights[i+3]) << 24);
        };
        drive_weights(dut.luma_weights, sample.luma_weights);
        drive_weights(dut.cb_weights, sample.cb_weights);
        drive_weights(dut.cr_weights, sample.cr_weights);
        dut.cb_offset = sample.cb_offset & 63;
        dut.cr_offset = sample.cr_offset & 63;
"""

TAIL_STATE = r"""        unsigned tail = 0, blocks = 0, reconstructed = 0, tail_commits = 0;
        unsigned header_stalls = 0, block_stalls = 0, end_stalls = 0, pixel_stalls = 0;
        bool cbp_seen = false, transform_seen = false, header_seen = false, end_seen = false, drained = false;
        bool held_header = false, held_block = false, held_end = false, held_recon = false;
        bool send_pending = false;
        auto cabac = [this]() -> std::array<unsigned, 3> {
            return {dut.bits_read, dut.cod_range, dut.cod_offset};
        };
"""

DRIVE_TAIL = r"""            dut.update_ready = cycle % (gap + 1) == gap;
            dut.header_ready = cycle % (gap + 1) == gap;
            dut.block_ready = cycle % (gap + 1) == gap;
            dut.end_ready = cycle % (gap + 1) == gap;
            dut.recon_ready = cycle % (gap + 1) == gap;
            dut.slice_finish = end_seen && !drained;
            const unsigned group = std::min<unsigned>(3, sample.tail.size() - tail);
            if (group && cycle % (gap + 1) == 0) send_pending = true;
            dut.slice_data_valid = send_pending;
            dut.slice_data_count = group;
            dut.slice_data_last = group && tail + group == sample.tail.size();
            dut.slice_data = 0;
            for (unsigned byte = 0; byte < group; ++byte)
                dut.slice_data |= uint32_t(sample.tail[tail + byte]) << (8 * byte);
"""

CHECK_TAIL = r"""            if (dut.slice_data_valid && dut.slice_data_ready) {
                tail += group;
                send_pending = false;
            }
            check(!dut.slice_error, "original slice feeder reported a framing or exhaustion error");
            check(!held_header || dut.header_valid, "header valid dropped while stalled");
            check(!held_block || dut.block_valid, "coefficient valid dropped while stalled");
            check(!held_end || dut.end_valid, "terminate valid dropped while stalled");
            check(!held_recon || dut.recon_valid, "reconstructed pixels dropped while stalled");
            held_header = dut.header_valid && !dut.header_ready;
            held_block = dut.block_valid && !dut.block_ready;
            held_end = dut.end_valid && !dut.end_ready;
            held_recon = dut.recon_valid && !dut.recon_ready;
            header_stalls += held_header;
            block_stalls += held_block;
            end_stalls += held_end;
            pixel_stalls += held_recon;
            if (dut.tail_context_commit) {
                ++tail_commits;
                if (dut.tail_update_index == (sample.cbp >> 4 ? 81 : 77)) {
                    check(!cbp_seen && cabac() == sample.cbp_state, "stock post-CBP arithmetic state differs");
                    cbp_seen = true;
                }
                if (dut.tail_update_index == 399) {
                    check(cbp_seen && !transform_seen && cabac() == sample.transform_state,
                          "stock post-transform arithmetic state differs");
                    transform_seen = true;
                }
            }
            if (dut.header_valid) {
                const int delta = (dut.qp_delta & 64) ? int(dut.qp_delta) - 128 : dut.qp_delta;
                check(transform_seen && !header_seen && cabac() == sample.qp_state &&
                      (dut.chroma_pattern << 4 | dut.luma_pattern) == sample.cbp &&
                      dut.transform_8x8 == sample.transform && dut.qp == sample.final_qp && delta == sample.delta,
                      "stock CBP, transform size, QP or post-QP arithmetic state differs");
                if (dut.header_ready) header_seen = true;
            }
            if (dut.block_valid) {
                check(header_seen && blocks < sample.blocks.size() && dut.block_index == blocks,
                      "unexpected coefficient block index");
                const auto& expected_block = sample.blocks[blocks];
                check(dut.block_coded == expected_block.coded && dut.block_significant == expected_block.mask &&
                      dut.block_last == (blocks + 1 == sample.blocks.size()), "stock coded block or significant mask differs");
                for (unsigned i = 0; i < expected_block.levels.size(); ++i) {
                    uint16_t packed = dut.block_levels[i/2] >> (16 * (i%2));
                    if (int16_t(packed) != expected_block.levels[i])
                        throw std::runtime_error("stock signed coefficient differs at block " + std::to_string(blocks) +
                                                 " raster slot " + std::to_string(i));
                }
                if (dut.block_last) check(cabac() == sample.residual_state, "stock post-residual arithmetic state differs");
                if (dut.block_ready) ++blocks;
            }
            if (dut.end_valid) {
                check(!end_seen && !dut.end_error && !dut.end_of_slice && cabac() == sample.end_state,
                      "stock terminate bin or arithmetic state differs");
                if (dut.end_ready) end_seen = true;
            }
            if (dut.slice_complete) drained = true;
            if (dut.recon_valid) {
                check(!dut.recon_error && reconstructed < 12 && dut.recon_index == reconstructed &&
                      dut.recon_last == (reconstructed == 11), "unexpected reconstructed block index or status");
                const unsigned plane = reconstructed / 4;
                const unsigned size = plane == 0 ? 8 : 4;
                const unsigned stride = 2 * size;
                const unsigned origin = size * (reconstructed % 2) + size * stride * (reconstructed / 2 % 2);
                const unsigned offset = plane == 0 ? 0 : 192 + 64 * plane;
                for (unsigned i = 0; i < size * size; ++i) {
                    const unsigned pos = offset + origin + stride * (i / size) + i % size;
                    const uint8_t value = dut.recon_pixels[i/4] >> (8 * (i%4));
                    if (value != sample.reconstructed[pos])
                        throw std::runtime_error("stock reconstructed pixel differs at sample " + std::to_string(pos) +
                                                 ", RTL " + std::to_string(value) +
                                                 ", stock " + std::to_string(sample.reconstructed[pos]));
                }
                if (dut.recon_ready) ++reconstructed;
            }

            if (pos == expected.size()) {
                check(!dut.fetch_valid && !dut.out_valid, "prediction emitted data after the last macroblock sample");
                tick();
                continue;
            }

"""


def stage(source, work):
    base = stage_mvd_driver(source, work)
    text = base.read_text().replace("Vsony_first_mvd_motion_tb", "Vsony_first_inter_tail_tb")
    marker = "    std::array<uint8_t, 384> expected;\n"
    text = change(text, marker, marker + FIELDS)
    text = change(text, "    return true;\n}", READ + "    return true;\n}")
    marker = "        dut.payload = sample.payload;\n"
    text = change(text, marker, SET_WEIGHTS + marker)
    marker = "        dut.fetch_ready = dut.fetch_response_valid = dut.fetch_response_error = dut.out_ready = 0;"
    text = change(text, marker, marker + "\n        dut.slice_data_valid = dut.header_ready = dut.block_ready = dut.end_ready = dut.recon_ready = 0;")
    text = change(text, """        dut.slice_finish = 1;
        tick();
        check(dut.slice_complete && !dut.slice_error, "bounded original CABAC window did not drain");
        dut.slice_finish = 0;
""", "")
    text = change(text, "std::array<unsigned, 2> predict(", "std::array<unsigned, 7> predict(")
    text = change(text, "        uint8_t response_sample = 0;\n", TAIL_STATE + "        uint8_t response_sample = 0;\n")
    text = change(text, "pos < expected.size();", "pos < expected.size() || reconstructed < 12 || !drained;")
    marker = "            dut.fetch_ready = cycle % (gap + 1) == 0;\n"
    text = change(text, marker, DRIVE_TAIL + marker)
    marker = "            const auto [plane, x, y] = position(pos);\n"
    text = change(text, marker, CHECK_TAIL + marker)
    text = change(text, "        return {fetches, clamps};", """        check(blocks == 14 && header_seen && end_seen && tail == sample.tail.size() &&
              dut.context_updates == sample.mvd_updates.size() + 4 + tail_commits,
              "incomplete live inter syntax, coefficient schedule or context accounting");
        return {fetches, clamps, tail_commits, header_stalls, block_stalls, end_stalls, pixel_stalls};""")
    text = change(text, """            const auto [reads, clamps] = dut.predict(reference, sample, gap);
            std::cout << sample.au << ' ' << sample.expected.size() << ' ' << sample.mvd_updates.size() << ' '
                      << reads << ' ' << clamps << '\\n';""", """            const auto result = dut.predict(reference, sample, gap);
            std::cout << sample.au << ' ' << sample.expected.size() << ' ' << sample.mvd_updates.size();
            for (unsigned value : result) std::cout << ' ' << value;
            std::cout << '\\n';""")
    target = work / "sony_first_inter_tail_tb.cpp"
    target.write_text(text)
    return target
