"""Connect the sealed sparse replay to the reusable cached reference wrapper."""

from stage_mvd_replay import change


def top(path):
    source = change(path.read_text(), "    input logic fetch_ready,\n", "    output logic fetch_ready,\n")
    source = change(source, """    input logic fetch_response_valid,
    output logic fetch_response_ready,
    input logic [255:0] fetch_response_data,
    input logic fetch_response_error,
""", """    output logic fetch_response_valid,
    output logic fetch_response_ready,
    output logic [255:0] fetch_response_data,
    output logic fetch_response_error,
    input logic reference_valid,
    output logic reference_ready,
    input logic [32:0] reference_base,
    input logic [31:0] reference_generation,
    output logic bank_arvalid,
    input logic bank_arready,
    output logic [32:0] bank_araddr,
    input logic bank_rvalid,
    output logic bank_rready,
    input logic [255:0] bank_rdata,
    input logic [1:0] bank_rresp,
    input logic bank_rlast,
    output logic bank_protocol_error,
""")
    source = change(source, """    avc_uhd_inter_p_packed_predict #(.SELECTIVE_TAPS(1'b1), .MAX_OUTSTANDING(4)) predictor (
        .clk, .reset, .invalidate_valid(1'b0), .invalidate_ready(),
        .start_valid(accept_mvd && mvd_valid && !mvd_error && recon_start_ready), .start_ready(predictor_ready),
        .reference_handle(16'h3124), .origin_x({macroblock_x, 4'b0}), .origin_y({macroblock_y, 4'b0}),
""", """    avc_p_packed_cached_predictor predictor (
        .clk, .reset, .reference_valid, .reference_ready, .reference_handle(16'h3124), .reference_base,
        .reference_generation, .start_handle(16'h3124), .start_generation(reference_generation),
        .bank_arvalid, .bank_arready, .bank_araddr, .bank_rvalid, .bank_rready, .bank_rdata, .bank_rresp,
        .bank_rlast, .bank_protocol_error,
        .start_valid(accept_mvd && mvd_valid && !mvd_error && recon_start_ready), .start_ready(predictor_ready),
        .origin_x({macroblock_x, 4'b0}), .origin_y({macroblock_y, 4'b0}),
""")
    path.write_text(source)


def driver(path):
    source = change(path.read_text(), "    bool native_started = false;\n", """    bool native_started = false;
    static constexpr uint64_t reference_base = UINT64_C(0x130000000);
    std::array<unsigned, 5> reference_counters{};

    void setup_reference() {
        dut.reference_base = reference_base;
        dut.reference_generation = 42;
        dut.reference_valid = 1;
        dut.eval();
        check(dut.reference_ready, "native reference generation could not start");
        tick();
        dut.reference_valid = 0;
        dut.eval();
        ++reference_counters[4];
    }
""")
    source = change(source, "            dut.reset = !native_started;\n", """            const bool activate_reference = !native_started;
            dut.reset = activate_reference;
""")
    source = change(source, "            dut.fetch_ready = dut.fetch_response_valid = dut.fetch_response_error = dut.out_ready = 0;\n",
                    "            dut.bank_arready = dut.bank_rvalid = dut.out_ready = 0;\n")
    source = change(source, '            check(dut.event_ready, "CABAC feeder not ready");',
                    '            if (activate_reference) setup_reference();\n'
                    '            check(dut.event_ready, "CABAC feeder not ready");')
    source = change(source, "    unsigned copied_luma8() const { return luma8_copies; }",
                    "    unsigned copied_luma8() const { return luma8_copies; }\n"
                    "    const auto& cache_totals() const { return reference_counters; }")
    source = change(source, "        dut.event_valid = dut.fetch_ready = dut.fetch_response_valid = dut.fetch_response_error = dut.out_ready = 0;",
                    "        dut.event_valid = dut.bank_arready = dut.bank_rvalid = dut.reference_valid = dut.out_ready = 0;\n"
                    "        dut.bank_rresp = 0;\n        dut.bank_rlast = 1;")
    source = change(source, "        std::deque<Beat> pending;\n",
                    "        std::deque<Beat> pending;\n        std::deque<unsigned> logical;\n"
                    "        bool held_ar = false;\n        uint64_t prior_ar = 0;\n")
    source = change(source, """            dut.fetch_ready = pending.size() < 4 &&
                              (long_refill ? cycle % 7 >= 2 : cycle % (gap + 1) == 0);
            dut.fetch_response_valid = !pending.empty() && cycle >= pending.front().due;
            if (dut.fetch_response_valid) {
                const auto address = pending.front().address;
                for (unsigned word = 0; word < 8; ++word) {
                    dut.fetch_response_data[word] = 0;
                    for (unsigned byte = 0; byte < 4; ++byte)
                        dut.fetch_response_data[word] |= uint32_t(reference[address + word * 4 + byte]) << (8 * byte);
                }
            }
            dut.fetch_response_error = 0;
""", """            dut.bank_arready = pending.size() < 4 &&
                               (long_refill ? cycle % 7 >= 2 : cycle % (gap + 1) == 0);
            dut.bank_rvalid = !pending.empty() && cycle >= pending.front().due;
            if (dut.bank_rvalid) {
                const auto address = pending.front().address;
                for (unsigned word = 0; word < 8; ++word) {
                    dut.bank_rdata[word] = 0;
                    for (unsigned byte = 0; byte < 4; ++byte)
                        dut.bank_rdata[word] |= uint32_t(reference[address + word * 4 + byte]) << (8 * byte);
                }
            }
""")
    source = change(source, """            if (pos == expected.size()) {
                check(!dut.fetch_valid && !dut.out_valid, "prediction emitted data after the last macroblock sample");
                tick();
                continue;
            }

            const auto [plane, x, y] = position(pos);
""", """            check(!dut.bank_protocol_error, "cache generated an unexpected Bank A protocol error");
            check(!held_ar || (dut.bank_arvalid && dut.bank_araddr == prior_ar), "bank request changed while stalled");
            held_ar = dut.bank_arvalid && !dut.bank_arready;
            if (held_ar) {
                prior_ar = dut.bank_araddr;
                ++reference_counters[2];
            }
            if (!pending.empty() && !dut.bank_rvalid) ++reference_counters[3];
            if (dut.bank_rvalid && dut.bank_rready) {
                check(!pending.empty(), "unexpected Bank A return");
                pending.pop_front();
            }
""")
    source = change(source, """                check(!pending.empty(), "unexpected reference response retirement");
                pending.pop_front();
""", """                check(!logical.empty() && !dut.fetch_response_error, "unexpected native cache response");
                const auto address = logical.front();
                for (unsigned word = 0; word < 8; ++word)
                    for (unsigned byte = 0; byte < 4; ++byte)
                        check(uint8_t(dut.fetch_response_data[word] >> (8 * byte)) ==
                              reference[address + word * 4 + byte], "cached RTL read differs from native AU0");
                logical.pop_front();
                ++reference_counters[1];
""")
    source = change(source, "check(pending.size() < 4 && dut.fetch_handle == handle", "check(logical.size() < 4 && dut.fetch_handle == handle")
    source = change(source, """                const unsigned delay = long_refill ? 9 + cycle % 5 : 1 + (gap ? fetches % (gap + 1) : 0);
                pending.push_back({cycle + delay, address});
                maximum_reference_beats = std::max(maximum_reference_beats, unsigned(pending.size()));
                ++fetches;
            }
            if (dut.out_valid) {
""", """                logical.push_back(address);
                maximum_reference_beats = std::max(maximum_reference_beats, unsigned(logical.size()));
                ++fetches;
            }
            if (dut.bank_arvalid && dut.bank_arready) {
                check(dut.fetch_valid && dut.fetch_ready && !logical.empty() &&
                      dut.bank_araddr == reference_base + logical.back(), "bank miss lost its native logical address");
                const unsigned delay = long_refill ? 9 + cycle % 5 : 1 + (gap ? fetches % (gap + 1) : 0);
                pending.push_back({cycle + delay, logical.back()});
                ++reference_counters[0];
            }
            if (pos == expected.size()) {
                check(!dut.fetch_valid && !dut.out_valid && !dut.bank_arvalid, "prediction emitted data after the last macroblock sample");
                tick();
                continue;
            }
            const auto [plane, x, y] = position(pos);
            if (dut.out_valid) {
""")
    source = change(source, 'check(pending.empty(), "reference beat survived macroblock retirement");',
                    'check(pending.empty() && logical.empty(), "reference beat survived macroblock retirement");')
    source = change(source, "    std::array<unsigned, 3> prior_sparse{};\n",
                    "    std::array<unsigned, 3> prior_sparse{};\n    std::array<unsigned, 5> prior_cache{};\n")
    source = change(source, """                prior_cycles = dut.cycles();
""", """                std::cerr << "VCL_CACHE " << sample.x;
                for (unsigned i = 0; i < prior_cache.size(); ++i) {
                    const auto current = dut.cache_totals()[i];
                    std::cerr << ' ' << current - prior_cache[i];
                    prior_cache[i] = current;
                }
                std::cerr << '\\n';
                prior_cycles = dut.cycles();
""")
    path.write_text(source)
