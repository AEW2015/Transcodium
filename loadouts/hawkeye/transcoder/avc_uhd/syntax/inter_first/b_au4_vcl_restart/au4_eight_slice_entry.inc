int main(int argc, char** argv) try {
    check(argc == 10, "expected two references, vectors, co-located records, schedules and three intra cases");
    const std::array<std::vector<uint8_t>, 2> refs{frames(argv[1]), frames(argv[2])};
    const bool ordered = std::stoul(argv[5]) != 0;
    const bool shared = std::stoul(argv[6]) != 0;
    const unsigned gap = ordered ? 3 : 0;
    const std::array<IntraCase, 3> intras{read_intra(argv[7]), read_intra(argv[8]), read_intra(argv[9])};
    constexpr std::array<unsigned, lane_count + 1> boundaries{
        0, second_vcl_start, third_vcl_start, fourth_vcl_start, fifth_vcl_start,
        sixth_vcl_start, seventh_vcl_start, eighth_vcl_start, eighth_vcl_end + 1};
    std::array<std::streampos, lane_count> vector_offsets{}, colocated_offsets{};
    {
        std::ifstream input(argv[3]), colocated(argv[4]);
        NativeCase sample;
        unsigned slice = 0;
        for (unsigned address = 0; address <= eighth_vcl_end; ++address) {
            if (native_start(address)) {
                check(slice < lane_count, "too many native AU4 slice starts");
                sample.tail.clear();
                vector_offsets[slice] = input.tellg();
                colocated_offsets[slice++] = colocated.tellg();
            }
            if (std::any_of(intras.begin(), intras.end(), [&](const IntraCase& item) { return item.address == address; }))
                continue;
            std::string line;
            check(read_case(input, sample) && sample.x == address &&
                  bool(std::getline(colocated, line)), "native AU4 index ends early");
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
        const IntraCase* active_intra = nullptr;
        NativeCase sample;
        uint64_t reads = 0;
        for (unsigned address = first; address <= last; ++address) {
            const auto candidate = std::find_if(intras.begin(), intras.end(),
                                                [&](const IntraCase& item) { return item.address == address; });
            if (candidate != intras.end()) {
                const auto& intra_case = *candidate;
                active_intra = &intra_case;
                dut.report_prefix("INTER_PREFIX", address);
                dut.load_intra_weights(intra_case);
                dut.finish_intra(intra_case, gap);
                dut.verify_committed_edges(intra_case);
                dut.report_prefix("INTRA_PREFIX", address + 1);
                continue;
            }
            const auto published = dut.intra_publication_matches();
            unsigned record, active, intra, long_term, whole, ref0;
            uint64_t x, y;
            check(bool(colocated >> record >> active >> intra >> long_term >> whole >> ref0 >> x >> y) &&
                  record == address, "missing original AU3 co-located record");
            check(read_case(input, sample) && sample.x == address && active == (sample.direction == 4 || sample.direction == 6),
                  "native AU4 slice stimulus differs");
            dut.colocated(active, intra, long_term, whole, ref0, x, y);
            try {
                const auto result = dut.predict(refs, sample, gap, 0, 0, ordered);
                reads += result[0];
                lane_trace() << "MB " << address << ' ' << sample.au << ' ' << dut.reference_handle() << ' '
                             << sample.expected.size() << ' ' << sample.blocks.size() << ' ' << sample.mvd_updates.size()
                             << ' ' << result[0] << ' ' << result[2] << '\n';
                if (active_intra && (address == active_intra->address + 1 || address == active_intra->address + 240)) {
                    const auto samples = dut.intra_publication_matches() - published;
                    check(samples == 32, "original inter successor did not recover the intra edge");
                    lane_trace() << "INTRA_READBACK " << address << ' ' << samples << '\n';
                }
                if (sample.direction == 2 || sample.direction == 6)
                    lane_trace() << "L1_READ " << address << ' ' << dut.reference_handle() << ' ' << result[0] << ' '
                                 << sample.mv_x << ' ' << sample.mv_y << '\n';
                if (address < last) dut.report_prefix("MB_END", address + 1);
            } catch (const std::exception& error) {
                throw std::runtime_error(name + " MB " + std::to_string(address) + ": " + error.what());
            }
        }
        const std::string output = name + ".i420";
        dut.save_span(output.c_str(), first, last);
        lane_trace() << "SLICE_TOTAL " << first << ' ' << last << ' ' << dut.cycles() << ' ' << reads << ' ' << dut.peak() << '\n';
    });
    fabric.set_references(refs);
    fabric.run();
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
