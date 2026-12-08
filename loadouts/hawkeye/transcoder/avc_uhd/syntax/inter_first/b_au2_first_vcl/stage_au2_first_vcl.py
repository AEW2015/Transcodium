"""Add the original AU2 VCL1 drain to the sealed continuous reentry driver."""

from stage_au2_prefix import change


def stage(driver, work):
    text = driver.read_text()
    text = change(text, "    Vsony_b_intra_tb dut;\n",
                  "    Vsony_b_intra_tb dut;\n    const unsigned native_last;\n    const bool complete_vcl;\n")
    text = change(text, "    Predictor() {", "    Predictor(unsigned last, bool complete) : native_last(last), complete_vcl(complete) {")
    text = change(text, "const bool last_in_window = false;", "const bool last_in_window = complete_vcl && sample.x == native_last;")
    text = change(text, "const bool original_terminates = false;", "const bool original_terminates = last_in_window;")
    marker = "        return {fetches, clamps, tail_commits, header_stalls, block_stalls, end_stalls, pixel_stalls};\n"
    text = change(text, marker, r'''        if (last_in_window) {
            check(drained && bytes_accepted == source_data.size(), "the original first VCL did not drain its full CABAC payload");
            std::cout << "VCL_END " << sample.x << ' ' << dut.bits_read << ' ' << dut.cod_range << ' '
                      << dut.cod_offset << ' ' << unsigned(dut.end_of_slice) << ' ' << bytes_accepted + 8 << '\n';
        }
''' + marker)
    text = change(text, '    check(argc == 7, "expected AU0 I420, stall schedule, last address, native inter vectors, and two intra vectors");',
                  '    check(argc == 9, "expected AU0 I420, stall schedule, end address, native inter vectors, three intra vectors, and completion flag");')
    text = change(text, "    const std::array<IntraCase, 2> intra{read_intra(argv[5]), read_intra(argv[6])};\n    Predictor dut;",
                  "    const std::array<IntraCase, 3> intra{read_intra(argv[5]), read_intra(argv[6]), read_intra(argv[7])};\n"
                  "    const bool complete = std::stoul(argv[8]) != 0;\n    Predictor dut(last, complete);")
    marker = "                dut.report_prefix(\"LIVE_INTER\", address + 1);\n            }\n"
    text = change(text, marker, r'''                dut.report_prefix("LIVE_INTER", address + 1);
            } else if (next_intra && address == intra[next_intra - 1].address + 240) {
                const auto edges = dut.intra_publication_matches() - prior_edges;
                check(edges == 32, "the next picture row did not recover the intra bottom edge");
                std::cout << "INTRA_TOP_EDGE " << address << ' ' << intra[next_intra - 1].address << ' ' << edges << '\n';
            }
''')
    text = change(text, '    dut.report_prefix("WINDOW_END", address);', '    if (!complete) dut.report_prefix("WINDOW_END", address);')
    path = work / driver.name
    path.write_text(text)
    return path
