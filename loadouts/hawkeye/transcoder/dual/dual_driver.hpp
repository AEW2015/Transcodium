std::array<Picture, FrameCount> load_pictures(const char* fixture_table, const char* expected_capture) {
    std::ifstream cases(fixture_table);
    require(cases.good(), "Unable to open pinned fixture table");
    std::array<Picture, FrameCount> fixtures;
    unsigned output_offset = 0;
    for (auto& frame : fixtures) {
        std::string packet, scaled;
        unsigned start, size, scaled_offset;
        require(bool(cases >> frame.label >> packet >> start >> size >> scaled >> scaled_offset >> frame.output_size),
                "Missing pinned frame");
        require(frame.output_size > 0 && frame.output_size <= 65536, "Invalid reference frame size");
        frame.packet = file_range(packet, start, size);
        frame.nv12 = file_range(scaled, scaled_offset, HdBytes);
        frame.expected_output = file_range(expected_capture, output_offset, frame.output_size);
        output_offset += frame.output_size;
    }
    return fixtures;
}

int main(int argc, char** argv) try {
    struct RestoreContext {
        VerilatedContext* previous = Verilated::threadContextp();
        ~RestoreContext() { Verilated::threadContextp(previous); }
    } restore_context;
    if (argc == 2 && std::string(argv[1]) == "--context-smoke") {
        const std::array<Picture, FrameCount> pictures{};
        std::array<Time, FrameCount> arrivals{};
        arrivals.fill(1000000);
        SharedDdr ddr(0, 0);
        Replay a(pictures, std::cout, ddr, 0, arrivals);
        Replay b(pictures, std::cout, ddr, 1, arrivals);
        a.start();
        b.start();
        for (unsigned i = 0; i < 100; ++i) {
            a.step();
            b.step();
        }
        return 0;
    }
    require(argc == 10,
            "Usage: dual A-cases A-expected A-output B-cases B-expected B-output schedule stall-start stall-duration");
    const auto a_fixtures = load_pictures(argv[1], argv[2]);
    const auto b_fixtures = load_pictures(argv[4], argv[5]);
    std::ofstream a_output(argv[3], std::ios::binary), b_output(argv[6], std::ios::binary);
    require(a_output.good() && b_output.good(), "Unable to open capture files");

    std::array<std::array<Time, FrameCount>, 2> arrivals{};
    std::ifstream schedule(argv[7]);
    for (auto& stream : arrivals) {
        for (auto& arrival : stream)
            require(bool(schedule >> arrival), "Missing frame arrival time");
        require(std::is_sorted(stream.begin(), stream.end()), "Out-of-order frame arrival schedule");
    }

    SharedDdr ddr(std::stoull(argv[8]), std::stoull(argv[9]));
    Replay a(a_fixtures, a_output, ddr, 0, arrivals[0]);
    Replay b(b_fixtures, b_output, ddr, 1, arrivals[1]);
    a.start();
    b.start();
    while (!a.done() || !b.done()) {
        require(a.next_edge() == b.next_edge(), "The two RTL instances left the common clock timeline");
        require(a.next_edge() < 400000000000ULL, "Dual-stream replay watchdog");
        a.step();
        b.step();
    }
    a.verify();
    b.verify();
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
