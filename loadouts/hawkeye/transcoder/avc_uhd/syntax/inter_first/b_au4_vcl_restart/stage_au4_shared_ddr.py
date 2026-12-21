"""Adapt the sealed AU4 Verilator driver to four live slice lanes and a host DDR BFM."""

from replay_au4_packed_reference import change
from replay_au4_vcl4_complete import driver as four_driver, raster as four_raster


MONITOR = "au4_raster_direct_trace.sv"


def monitor(source):
    return change(source, '$fopen("au4-raster-direct.log", "w")', '$fopen("au4-raster-direct.log", "a")')


def raster(source):
    return span_raster(four_raster(source))


def span_raster(source):
    source = change(source, "save_prefix(const char* path, unsigned macroblocks)",
                    "save_span(const char* path, unsigned first, unsigned last)")
    source = change(source, "check(count == macroblocks * 384", "check(count == (last - first + 1) * 384")
    return change(source, "for (unsigned address = 0; address < macroblocks; ++address)",
                  "for (unsigned address = first; address <= last; ++address)")


def context_driver(source):
    source = source[:source.index("int main(int argc, char** argv) try")]
    source = change(source, "#include <vector>\n",
                    "#include <vector>\n#include <exception>\n#include <functional>\n#include <ucontext.h>\n")
    source = change(source, '#include "au4_vcl_raster.inc"\n', '#include "au4_vcl_raster.inc"\n#include "au4_shared_ddr_bus.inc"\n')
    source = change(source, "    void tick() {\n        ++model_cycles;",
                    "    void tick() {\n        active_fabric->yield(Pause::clock);\n        ++model_cycles;")
    source = change(source, "    Predictor(unsigned last, bool complete) : native_last(last), complete_vcl(complete) {",
                    "    Predictor(unsigned last, const char* name) : dut(name), native_last(last), complete_vcl(true) {")
    source = change(source, "    void save_prefix(const char* path, unsigned count) const { raster.save_prefix(path, count); }",
                    "    void save_span(const char* path, unsigned first, unsigned last) const { raster.save_span(path, first, last); }")
    for label in ("VCL_START", "L0_GRID", "INTER4", "VCL_END"):
        source = change(source, f'std::cout << "{label} "', f'lane_trace() << "{label} "')
    source = change(source, "        std::cout << label << ' ' << dut.macroblock_address",
                    "        lane_trace() << label << ' ' << dut.macroblock_address")

    marker = """            dut.fetch_ready = pending.size() < 4 &&
                              (ordered_refills ? cycle % 7 >= 2 : cycle % (reference_gap + 1) == 0);
            dut.fetch_response_valid = !pending.empty() && cycle >= pending.front().due;"""
    source = change(source, marker, """            if (active_fabric->uses_shared()) {
                dut.fetch_ready = dut.fetch_response_valid = 0;
                dut.fetch_response_error = 0;
                dut.out_ready = cycle % (prediction_gap + 1) == prediction_gap;
                dut.eval();
                const bool offered = dut.fetch_valid;
                const unsigned plane = dut.fetch_plane, x = dut.fetch_x, y = dut.fetch_y;
                check(!offered || plane < 3, "invalid lane offer plane");
                const Offer bus_offer{dut.fetch_handle, plane, x, y, !offered ? 0 : offset[plane] + y * width[plane] + x};
                const auto decision = active_fabric->memory_intent({offered, pending.size() < 4,
                                                                   bool(dut.fetch_response_ready), bus_offer});
                dut.fetch_ready = decision.grant;
                dut.fetch_response_valid = decision.response;
                dut.eval();
                if (decision.grant)
                    check(dut.fetch_valid && dut.fetch_handle == bus_offer.handle && dut.fetch_plane == bus_offer.plane &&
                          dut.fetch_x == bus_offer.x && dut.fetch_y == bus_offer.y, "granted DDR offer changed on local ready");
                if (decision.response)
                    check(dut.fetch_response_ready && !pending.empty() && pending.front().address == decision.offset,
                          "tagged DDR response reached the wrong lane or address");
            } else {
                dut.fetch_ready = pending.size() < 4 &&
                                  (ordered_refills ? cycle % 7 >= 2 : cycle % (reference_gap + 1) == 0);
                dut.fetch_response_valid = !pending.empty() && cycle >= pending.front().due;
            }""")
    source = change(source, """                pending.push_back({address, cycle + latency});
                peak_reads""", """                pending.push_back({address, cycle + latency});
                active_fabric->observe_read({dut.fetch_handle, read_plane, read_x, read_y, address});
                peak_reads""")
    return source


def driver(source):
    return context_driver(four_driver(source)) + r'''
int main(int argc, char** argv) try {
    check(argc == 7, "expected native reference frames, source vectors, co-located records and two schedule flags");
    const std::array<std::vector<uint8_t>, 2> refs{frames(argv[1]), frames(argv[2])};
    const bool ordered = std::stoul(argv[5]) != 0;
    const bool shared = std::stoul(argv[6]) != 0;
    const unsigned syntax_gap = ordered ? 3 : 0;
    constexpr std::array<unsigned, 5> boundaries{0, second_vcl_start, third_vcl_start, fourth_vcl_start, fourth_vcl_end + 1};
    std::array<std::streampos, lane_count> vector_offsets{}, colocated_offsets{};
    {
        std::ifstream input(argv[3]), colocated(argv[4]);
        NativeCase sample;
        unsigned slice = 0;
        for (unsigned address = 0; address <= fourth_vcl_end; ++address) {
            if (native_start(address)) {
                sample.tail.clear();
                vector_offsets[slice] = input.tellg();
                colocated_offsets[slice++] = colocated.tellg();
            }
            check(read_case(input, sample) && sample.x == address, "native AU4 vector index differs");
            std::string line;
            check(bool(std::getline(colocated, line)), "native AU3 co-located index ends early");
        }
        unsigned unexpected;
        check(slice == lane_count && !(input >> unexpected) && input.eof() &&
              !(colocated >> unexpected) && colocated.eof(), "unexpected trailing native AU4 records");
    }
    VerilatedContext verilog;
    verilog.threads(1);
    Verilated::threadContextp(&verilog);
    Fabric fabric(shared, ordered, [&](unsigned index) {
        std::ifstream input(argv[3]), colocated(argv[4]);
        input.seekg(vector_offsets[index]);
        colocated.seekg(colocated_offsets[index]);
        const unsigned first = boundaries[index], last = boundaries[index + 1] - 1;
        const std::string name = "slice" + std::to_string(index + 1);
        Predictor dut(last, name.c_str());
        NativeCase sample;
        uint64_t reads = 0;
        for (unsigned address = first; address <= last; ++address) {
            unsigned record, active, intra, long_term, whole, ref0;
            uint64_t x, y;
            check(bool(colocated >> record >> active >> intra >> long_term >> whole >> ref0 >> x >> y) &&
                  record == address, "missing the native AU3 co-located record for this slice");
            check(read_case(input, sample) && sample.x == address && active == (sample.direction == 4),
                  "native AU4 slice stimulus differs");
            dut.colocated(active, intra, long_term, whole, ref0, x, y);
            try {
                const auto start = dut.cycles();
                const auto result = dut.predict(refs, sample, syntax_gap, 0, 0, ordered);
                reads += result[0];
                lane_trace() << "MB " << address << ' ' << sample.au << ' ' << dut.reference_handle() << ' '
                             << sample.expected.size() << ' ' << sample.blocks.size() << ' ' << sample.mvd_updates.size();
                for (const auto value : result) std::cout << ' ' << value;
                std::cout << ' ' << dut.cycles() - start << '\n';
                if (address < last) dut.report_prefix("MB_END", address + 1);
            } catch (const std::exception& error) {
                throw std::runtime_error(name + " MB " + std::to_string(address) + ": " + error.what());
            }
        }
        const std::string output = name + ".i420";
        dut.save_span(output.c_str(), first, last);
        lane_trace() << "SLICE_TOTAL " << first << ' ' << last << ' ' << dut.cycles() << ' ' << reads << ' ' << dut.peak() << '\n';
    });
    fabric.run();
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
'''
