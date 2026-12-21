"""Attach the sealed live-PPS decoder and DDR scoreboard to the slice publication wrapper."""

from stage_live_pps import change, driver as pps_driver, top as pps_top


TOP = "sony_au0_live_surface_tb"


def decoder_top(text):
    text = pps_top(text)
    text = change(text, "    input logic clk, rst,", "    input logic clk, rst, admit_slice,")
    text = change(text, "pps_ready && (!core_valid || core_ready)", "pps_ready && (!core_valid || (core_ready && admit_slice))")
    return change(text, "core_valid && pps_ready)", "core_valid && pps_ready && admit_slice)")


def driver(source, writer_test):
    text = pps_driver(source).replace("Vsony_au0_live_pps_tb", f"V{TOP}")
    text = change(text, "#include <cstdint>\n", "#include <cstdint>\n#include <deque>\n#include <optional>\n")
    begin = writer_test.index("struct AxiSink")
    end = writer_test.index("void launch(", begin)
    sink = writer_test[begin:end].replace("Vavc_uhd_i420_store", f"V{TOP}").replace("const Source &", "const std::vector<uint8_t> &")
    text = change(text, "class Replay {", """constexpr unsigned frame_bytes = 3840 * 2160 * 3 / 2;
constexpr uint64_t base = 0x1ff000000;
constexpr unsigned handle = 4381;
using Words = std::array<uint32_t, 8>;

""" + sink + """class Replay {""")
    text = change(text, f"    V{TOP} dut;", f"""    V{TOP} dut;
    AxiSink memory;
    unsigned codec_cycle = 0, writer_cycle = 0;

    void observe_memory(unsigned cycle) {{
        memory.advance(dut, cycle);
        if (dut.writer_done_valid && writer_cycle == 0) writer_cycle = cycle + 1;
        if (dut.codec_done_accepted) {{
            require(codec_cycle == 0, "decoder completion was accepted twice");
            codec_cycle = cycle + 1;
        }}
    }}

    void finish_surface(bool success, unsigned cycle) {{
        require(codec_cycle != 0 && writer_cycle != 0 && cycle + 1 > codec_cycle &&
                cycle + 1 >= writer_cycle && memory.drained(),
                "surface publication preceded accepted decoder completion or the last B");
        require(dut.surface_done_error != success && dut.surface_done_base == base &&
                dut.surface_done_handle == handle, "surface publication reported the wrong success or handle");
        const unsigned strip_y = 3840 * 256, full_y = 3840 * 2160, strip_c = strip_y / 4, full_c = full_y / 4;
        if (success) require(memory.pairs == (strip_y + 2 * strip_c) / 32, "surface missed an aligned write");
        for (unsigned beat = 0; beat < memory.written.size(); ++beat) {{
            const unsigned offset = beat * 32;
            const bool owned = offset < strip_y ||
                               (offset >= full_y && offset < full_y + strip_c) ||
                               (offset >= full_y + full_c && offset < full_y + full_c + strip_c);
            require(success ? bool(memory.written[beat]) == owned : !memory.written[beat] || owned,
                    "surface write escaped or skipped its assigned VCL1 plane");
        }}
        const unsigned surface_cycle = cycle + 1;
        dut.bvalid = dut.byte_valid = dut.done_ready = 0;
        for (unsigned hold = 0; hold < 4; ++hold) {{
            dut.eval();
            require(dut.surface_done_valid && dut.surface_done_error != success && dut.surface_done_base == base &&
                    dut.surface_done_handle == handle && !dut.awvalid && !dut.wvalid,
                    "held live surface result changed");
            tick();
        }}
        dut.surface_done_ready = 1;
        tick();
        require(!dut.surface_done_valid, "live surface result did not retire exactly once");
        std::cout << "SURFACE " << surface_cycle << ' ' << codec_cycle << ' ' << writer_cycle << ' '
                  << memory.pairs << ' ' << memory.replies << ' ' << memory.peak << ' ' << !success << '\\n';
    }}""")
    text = change(text, "    Replay() {", """    Replay(const std::vector<uint8_t>& stock, bool stalled) : memory(stock, stalled, false) {
        dut.surface_base = base;
        dut.surface_handle = handle;
        dut.surface_done_ready = dut.awready = dut.wready = dut.bvalid = 0;""")
    text = change(text, "dut.accept_coefficients = dut.pixels_ready = 0;", "dut.accept_coefficients = dut.pixel_output_enable = 0;")
    text = change(text, "dut.pixels_ready = cycle % (gap + 1) == 0;", "dut.pixel_output_enable = cycle % (gap + 1) == 0;")
    text = change(text, "dut.accept_coefficients = dut.pixels_ready = dut.done_ready = 1;",
                  "dut.accept_coefficients = dut.pixel_output_enable = dut.done_ready = 1;")
    text = change(text, """            dut.done_ready = cycle % (gap + 1) == gap;
            dut.eval();""", """            dut.done_ready = cycle % (gap + 1) == gap;
            memory.drive(dut, cycle);
            dut.eval();""")
    text = change(text, """            const bool done = dut.done_valid && dut.done_ready;
            if (dut.done_valid)""", """            if (dut.done_valid)""")
    text = change(text, """            tick();
            ++cycle;
            if (done) return last_pixels;""", """            observe_memory(cycle);
            if (dut.surface_done_valid) {
                finish_surface(true, cycle);
                return last_pixels;
            }
            tick();
            ++cycle;""")
    text = change(text, "for (unsigned cycle = 0; cycle < 500000; ++cycle)", "for (unsigned cycle = 0; cycle < 6000000; ++cycle)")
    text = change(text, """            if (dut.byte_valid) dut.byte_data = annexb[sent];
            dut.eval();""", """            if (dut.byte_valid) dut.byte_data = annexb[sent];
            memory.drive(dut, cycle);
            dut.eval();""")
    text = change(text, """                std::cout << "REJECT " << unsigned(dut.ingress_error) << " 0 0\\n";""",
                  """                require(!dut.surface_done_valid && memory.pairs == 0, "rejected PPS started a surface");
                std::cout << "REJECT " << unsigned(dut.ingress_error) << " 0 0\\n";""")
    text = change(text, """            if (dut.done_valid) {
                require(!missing_pps && !pps_fault && dut.done_error && !dut.end_of_slice && header_count == 1 && sent == annexb.size(),
                        "truncated IDR payload returned unexpected completion");
                std::cout << "REJECT " << unsigned(dut.done_error) << ' ' << header_count << ' ' << pixels_retired << '\\n';
                return;
            }
            tick();""", """            if (dut.codec_done_accepted) {
                require(!missing_pps && !pps_fault && dut.done_error && !dut.end_of_slice && header_count == 1 && sent == annexb.size(),
                        "truncated IDR payload returned unexpected completion");
                std::cout << "REJECT " << unsigned(dut.done_error) << ' ' << header_count << ' ' << pixels_retired << '\\n';
            }
            observe_memory(cycle);
            if (dut.surface_done_valid) {
                finish_surface(false, cycle);
                return;
            }
            tick();""")
    text = change(text, "argc == 7", "argc == 8")
    return change(text, "    Replay replay;", """    std::vector<uint8_t> stock(frame_bytes);
    std::ifstream stock_file(argv[7], std::ios::binary);
    require(bool(stock_file.read(reinterpret_cast<char*>(stock.data()), stock.size())) &&
            stock_file.peek() == std::char_traits<char>::eof(), "expected one pinned stock AU0 surface");
    Replay replay(stock, gap != 0 || scenario != "complete");""")
