"""Attach the cache to the sealed original inter reconstruction bench."""

from stage_mvd_replay import change


TOP = "sony_cached_inter_tb"
FETCH_PROBE_PORTS = """    input logic cache_enable,
    output logic predictor_request_valid, predictor_request_ready, cache_hit_commit,
    output logic [15:0] predictor_request_handle,
    output logic [1:0] predictor_request_plane,
    output logic [11:0] predictor_request_x, predictor_request_y,
"""

CACHE = """    avc_uhd_inter_reference_cache reference_cache (
        .clk, .reset, .start_valid(accept_mvd && mvd_valid && !mvd_error && predictor_ready && recon_start_ready),
        .start_ready(cache_start_ready), .start_handle(16'h3124),
        .start_cache_luma(cache_enable && ({mvd_x[1:0], mvd_y[1:0]} != 0)),
        .start_cache_chroma(cache_enable && ({mvd_x[2:0], mvd_y[2:0]} != 0)),
        .request_valid(predictor_request_valid), .request_ready(predictor_request_ready),
        .request_handle(predictor_request_handle), .request_plane(predictor_request_plane),
        .request_x(predictor_request_x), .request_y(predictor_request_y),
        .response_valid(predictor_response_valid), .response_ready(predictor_response_ready),
        .response_pixel(predictor_response_pixel), .response_error(predictor_response_error),
        .hit_commit(cache_hit_commit),
        .fetch_valid, .fetch_ready, .fetch_handle, .fetch_plane, .fetch_x, .fetch_y,
        .fetch_response_valid, .fetch_response_ready, .fetch_response_pixel, .fetch_response_error
    );
"""


def stage_top(original, work):
    text = original.read_text().replace("sony_first_inter_tail_tb", TOP, 1)
    marker = "    output logic fetch_valid,"
    text = change(text, marker, FETCH_PROBE_PORTS + marker)
    marker = "    logic predictor_ready, recon_start_ready;"
    text = change(text, marker, "    logic predictor_ready, recon_start_ready, cache_start_ready;\n"
                                "    logic predictor_response_valid, predictor_response_ready, predictor_response_error;\n"
                                "    logic [7:0] predictor_response_pixel;")
    for handshake in (
        "mvd_ready(accept_mvd && predictor_ready && recon_start_ready)",
        "start_valid(accept_mvd && mvd_valid && !mvd_error && recon_start_ready)",
        "start_valid(accept_mvd && mvd_valid && !mvd_error && predictor_ready)",
    ):
        text = change(text, handshake, handshake[:-1] + " && cache_start_ready)")
    text = change(text, """        .fetch_valid, .fetch_ready, .fetch_handle, .fetch_plane, .fetch_x, .fetch_y,
        .fetch_response_valid, .fetch_response_ready, .fetch_response_pixel, .fetch_response_error,
""", """        .fetch_valid(predictor_request_valid), .fetch_ready(predictor_request_ready),
        .fetch_handle(predictor_request_handle), .fetch_plane(predictor_request_plane),
        .fetch_x(predictor_request_x), .fetch_y(predictor_request_y),
        .fetch_response_valid(predictor_response_valid), .fetch_response_ready(predictor_response_ready),
        .fetch_response_pixel(predictor_response_pixel), .fetch_response_error(predictor_response_error),
""")
    text = change(text, "endmodule", CACHE + "endmodule")
    target = work / f"{TOP}.sv"
    target.write_text(text)
    return target


FETCHES = r"""            if (dut.predictor_request_valid && dut.predictor_request_ready) {
                check(tap < taps * taps, "predictor requested an extra tap");
                const int anchor_x = static_cast<int>(x) + floor_div(mv_x, units);
                const int anchor_y = static_cast<int>(y) + floor_div(mv_y, units);
                const int first = taps == 6 ? -2 : 0;
                const int tap_x = anchor_x + static_cast<int>(tap % taps) + first;
                const int tap_y = anchor_y + static_cast<int>(tap / taps) + first;
                const unsigned source_x = std::clamp(tap_x, 0, int(width[plane] - 1));
                const unsigned source_y = std::clamp(tap_y, 0, int(height[plane] - 1));
                const Address expected_address{plane, source_x, source_y};
                const Address predictor_address{dut.predictor_request_plane, dut.predictor_request_x, dut.predictor_request_y};
                check(dut.predictor_request_handle == handle && predictor_address == expected_address,
                      "predictor source address or signed coordinate clamp differs");
                clamps += int(source_x) != tap_x || int(source_y) != tap_y;
                ++tap;
                ++logical_requests;
                const bool first_read = distinct.insert(expected_address).second;
                if (!cache_enabled || taps == 1 || first_read) expected_fetches.push_back(expected_address);
            }
            const Address address{dut.fetch_plane, dut.fetch_x, dut.fetch_y};
            if (held_fetch) check(dut.fetch_valid && address == held_address && dut.fetch_handle == handle,
                                  "external request changed while stalled");
            held_fetch = dut.fetch_valid && !dut.fetch_ready;
            held_address = address;
            if (dut.fetch_valid && dut.fetch_ready) {
                check(!pending && !expected_fetches.empty(), "unexpected or duplicate external read");
                check(dut.fetch_handle == handle && address == expected_fetches.front(), "external read address differs");
                expected_fetches.pop_front();
                const auto [read_plane, read_x, read_y] = address;
                response_sample = reference[offset[read_plane] + read_y * width[read_plane] + read_x];
                deliver_at = cycle + 1 + (gap ? fetches % (gap + 1) : 0);
                pending = true;
                ++fetches;
            }
            hits += dut.cache_hit_commit;
"""


def stage_driver(original, work):
    text = original.read_text().replace("Vsony_first_inter_tail_tb", f"V{TOP}")
    text = change(text, "#include <fstream>", "#include <deque>\n#include <fstream>\n#include <set>")
    text = change(text, "std::array<unsigned, 7> predict(", "std::array<unsigned, 12> predict(")
    text = change(text, "const NativeCase& sample, unsigned gap) {\n        start(sample, gap);",
                  "const NativeCase& sample, unsigned gap, bool cache_enabled) {\n"
                  "        dut.cache_enable = cache_enabled;\n        start(sample, gap);")
    marker = "        bool send_pending = false;"
    text = change(text, marker, marker + """
        using Address = std::array<unsigned, 3>;
        std::deque<Address> expected_fetches;
        std::set<Address> distinct;
        Address held_address{};
        bool held_fetch = false;
        unsigned logical_requests = 0, hits = 0, prediction_cycles = 0, cycle = 0;""")
    text = change(text, "for (unsigned cycle = 0; pos < expected.size()", "for (; pos < expected.size()")
    text = change(text, 'check(!dut.fetch_valid && !dut.out_valid, "prediction emitted data after the last macroblock sample");',
                  'check(!dut.fetch_valid && !dut.predictor_request_valid && !dut.out_valid && !pending,\n'
                  '                      "prediction emitted data after the last macroblock sample");')
    first = text.index("            if (dut.fetch_valid && dut.fetch_ready) {")
    last = text.index("            if (dut.fetch_response_valid && dut.fetch_response_ready) {", first)
    text = text[:first] + FETCHES + text[last:]
    text = change(text, "                    ++pos;\n                    tap = 0;",
                  "                    ++pos;\n                    if (pos == expected.size()) prediction_cycles = cycle + 1;\n                    tap = 0;")
    text = change(text, "        return {fetches, clamps, tail_commits, header_stalls, block_stalls, end_stalls, pixel_stalls};",
                  """        check(expected_fetches.empty() && hits + fetches == logical_requests,
              "incomplete physical reference traffic accounting");
        return {fetches, clamps, tail_commits, header_stalls, block_stalls, end_stalls, pixel_stalls,
                logical_requests, unsigned(distinct.size()), hits, prediction_cycles, cycle};""")
    text = change(text, 'check(argc == 4, "expected native I420 reference, CABAC/motion vectors, and stall count");',
                  'check(argc == 5, "expected I420 reference, vectors, stall count and cache enable");')
    text = change(text, "dut.predict(reference, sample, gap)", "dut.predict(reference, sample, gap, std::stoul(argv[4]) != 0)")
    target = work / f"{TOP}.cpp"
    target.write_text(text)
    return target
