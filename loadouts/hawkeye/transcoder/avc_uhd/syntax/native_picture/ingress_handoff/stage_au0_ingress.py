"""Attach the sealed native AU0 scoreboard to real Annex B ready/valid input."""


TOP = "sony_au0_ingress_tb"


def change(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"expected one sealed replay anchor for {before!r}")
    return text.replace(before, after)


def decoder(text):
    text = change(text, "    input logic slice_data_last,", "    input logic slice_data_last, slice_data_error,")
    return change(text, ".slice_data_error(1'b0)", ".slice_data_error")


def driver(text):
    text = text.replace("Vsony_native_row_pixels_tb", f"V{TOP}")
    text = change(text, "#include <iostream>\n", "#include <iostream>\n#include <iterator>\n")
    text = change(text, """    void save(const char* filename) const {
        require(writes == pixels.size(), "incomplete UHD surface");
        std::ofstream file(filename, std::ios::binary);
        file.write(reinterpret_cast<const char*>(pixels.data()), pixels.size());
        require(bool(file), "could not save the reconstructed UHD I420 frame");
    }""", """    void save(const char* filename) const {
        constexpr unsigned rows = 256;
        constexpr unsigned strip_y = rows * width, strip_c = strip_y / 4;
        constexpr unsigned full_y = width * height, full_c = full_y / 4;
        require(writes == strip_y + 2 * strip_c, "incomplete native first-slice strip");
        std::ofstream file(filename, std::ios::binary);
        file.write(reinterpret_cast<const char*>(pixels.data()), strip_y);
        file.write(reinterpret_cast<const char*>(pixels.data() + full_y), strip_c);
        file.write(reinterpret_cast<const char*>(pixels.data() + full_y + full_c), strip_c);
        require(bool(file), "could not save the reconstructed first-slice strip");
    }""")
    begin = text.index("        require(dut.event_ready")
    after = text.index("        dut.cb_offset", begin)
    text = text[:begin] + text[after:]
    text = change(text, """        dut.event_valid = 1;
        dut.eval();
        tick();
        dut.event_valid = 0;""", "        dut.eval();")
    text = change(text, "dut.event_valid = dut.slice_data_valid = dut.done_ready = 0;",
                  "dut.byte_valid = dut.byte_last = dut.done_ready = 0;")
    text = change(text, """    unsigned run(const Source& source, unsigned gap, Surface& surface) {
        start(source);
        unsigned sent = source.prefix_size, pending = 0, cycle = 0, last_pixels = 0;""",
                  """    unsigned run(const Source& source, const std::vector<uint8_t>& annexb, unsigned pps,
                 unsigned gap, Surface& surface) {
        start(source);
        unsigned sent = 0, cycle = 0, last_pixels = 0;
        bool pending = false, header = false;""")
    begin = text.index("            if (!pending && sent < source.rbsp.size()")
    after = text.index("            dut.accept_coefficients", begin)
    text = text[:begin] + """            if (!pending && sent < annexb.size() && cycle % (gap + 1) == 0) {
                pending = true;
                dut.byte_data = annexb[sent];
                dut.byte_last = sent + 1 == annexb.size();
            }
            dut.byte_valid = pending;
""" + text[after:]
    text = change(text, """            const unsigned new_bits = dut.bits_read;""", """            if (dut.ingress_error != 0)
                throw std::runtime_error("ingress status " + std::to_string(dut.ingress_error) +
                                         " after accepting byte " + std::to_string(sent));
            if (dut.header_accepted) {
                require(!header && dut.header_first_mb == source.first_mb && dut.header_qp == source.slice_qp &&
                        dut.header_cabac_start == source.start && dut.header_pps_id == pps,
                        "live parsed IDR header differs from the pinned source");
                header = true;
                std::cout << "HEADER " << unsigned(dut.header_cabac_start) << ' ' << unsigned(dut.header_qp)
                          << ' ' << unsigned(dut.header_pps_id) << ' ' << cycle << '\\n';
            }
            const unsigned new_bits = dut.bits_read;""")
    text = change(text, """                require(dut.cod_range == 510 && dut.cod_offset == source.initial_offset, "wrong original CABAC seed");""",
                  """                require(header && dut.cod_range == 510 && dut.cod_offset == source.initial_offset,
                        "wrong original CABAC seed from the live header");
                std::cout << "SEED " << unsigned(dut.cod_range) << ' ' << unsigned(dut.cod_offset) << '\\n';""")
    text = change(text, """            if (dut.slice_data_valid && dut.slice_data_ready) {
                sent += pending;
                pending = 0;
            }""", """            if (dut.byte_valid && dut.byte_ready) {
                ++sent;
                pending = false;
            }""")
    text = change(text, "retired == source.macroblocks.size() && sent == source.rbsp.size(),",
                  "retired == source.macroblocks.size() && sent == annexb.size(),")
    text = change(text, """    }
};
}

int main(int argc, char** argv) try {""", """    }

    void reject(const Source& source, const std::vector<uint8_t>& annexb, const std::string& scenario) {
        const bool missing_pps = scenario == "missing-pps";
        require(missing_pps || scenario == "truncated-payload", "unknown native ingress scenario");
        start(source);
        unsigned sent = 0, pixels_retired = 0, header_count = 0;
        dut.accept_coefficients = dut.pixels_ready = dut.done_ready = 1;
        for (unsigned cycle = 0; cycle < 500000; ++cycle) {
            dut.byte_valid = sent < annexb.size();
            dut.byte_last = sent + 1 == annexb.size();
            if (dut.byte_valid) dut.byte_data = annexb[sent];
            dut.eval();
            if (dut.byte_valid && dut.byte_ready) ++sent;
            if (dut.header_accepted) ++header_count;
            if (dut.pixels_valid) ++pixels_retired;
            require(header_count <= 1 && (!dut.mb_terminate_valid || !dut.mb_terminate_end),
                    "negative native input retired a positive CABAC slice");
            if (dut.ingress_error) {
                require(missing_pps && dut.ingress_error == 4 && header_count == 0 && pixels_retired == 0,
                        "unexpected negative ingress admission");
                std::cout << "REJECT " << unsigned(dut.ingress_error) << " 0 0\\n";
                return;
            }
            if (dut.done_valid) {
                require(!missing_pps && dut.done_error && !dut.end_of_slice && header_count == 1 && sent == annexb.size(),
                        "truncated IDR payload returned unexpected completion");
                std::cout << "REJECT " << unsigned(dut.done_error) << ' ' << header_count << ' ' << pixels_retired << '\\n';
                return;
            }
            tick();
        }
        throw std::runtime_error("native ingress rejection did not retire");
    }
};
}

int main(int argc, char** argv) try {""")
    start = text.index("    require(argc == 4")
    end = text.index("    return 0;", start)
    return text[:start] + """    require(argc == 7, "expected native vectors, gap, output strip, Annex B, PPS, and scenario");
    std::ifstream input(argv[1]), compressed(argv[4], std::ios::binary);
    require(bool(input) && bool(compressed), "could not open original compressed input or its private scoreboard");
    const std::vector<uint8_t> annexb{std::istreambuf_iterator<char>(compressed), std::istreambuf_iterator<char>()};
    const unsigned gap = std::stoul(argv[2]), pps = std::stoul(argv[5]);
    const std::string scenario(argv[6]);
    Replay replay;
    Source source;
    Surface surface;
    require(read(input, source) && source.au == 0 && source.first_mb == 0 && source.macroblocks.size() == 3840,
            "missing original AU0 VCL1 vectors");
    if (scenario == "complete") {
        const unsigned cycles = replay.run(source, annexb, pps, gap, surface);
        surface.save(argv[3]);
        std::cout << "COMPLETE " << cycles << ' ' << source.macroblocks.size() << ' ' << surface.size() << '\\n';
    } else {
        replay.reject(source, annexb, scenario);
    }
""" + text[end:]
