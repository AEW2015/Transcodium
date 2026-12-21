"""Configure the sealed live decoder for eight variable-length native slices and a UHD surface."""

from stage_row_cross import change


PREDICATES = """
    always_ff @(posedge clk) begin
        if (!rst && neighbor_valid && neighbor_ready) begin
            if (neighbor_top_available != (header_address >= first_mb + 16'd240) ||
                neighbor_top_right_available != (header_address >= first_mb + 16'd240 && (header_address % 16'd240 != 16'd239)) ||
                neighbor_top_left_available != (header_address >= first_mb + 16'd240 && (header_address % 16'd240 != 0)))
                $fatal(1, "same-slice neighbor availability differed at original MB %0d", header_address);
            if ((!neighbor_top_right_available && neighbor_top_right_pixels != 0) ||
                (!neighbor_top_left_available && neighbor_top_left_pixels != 0))
                $fatal(1, "unavailable same-slice neighbor supplied stale data at MB %0d", header_address);
        end
    end
"""

SURFACE = """
class Surface {
    static constexpr unsigned width = 3840, height = 2160;
    std::vector<uint8_t> pixels = std::vector<uint8_t>(width * height * 3 / 2);
    std::vector<uint8_t> filled = std::vector<uint8_t>(pixels.size());
    unsigned writes = 0;

public:
    void put(unsigned mb, unsigned plane, unsigned x, unsigned y, unsigned value) {
        const unsigned size = plane ? 8 : 16, stride = plane ? width / 2 : width;
        const unsigned base = plane ? width * height + (plane - 1) * (width * height / 4) : 0;
        const unsigned row = size * (mb / 240) + y, col = size * (mb % 240) + x;
        const unsigned address = base + row * stride + col;
        require(col < stride && row < (plane ? height / 2 : height) && address < pixels.size(),
                "absolute output pixel outside UHD surface");
        require(!filled[address], "duplicate accepted write to full UHD surface");
        pixels[address] = static_cast<uint8_t>(value);
        filled[address] = 1;
        ++writes;
    }

    void save(const char* filename) const {
        require(writes == pixels.size(), "incomplete UHD surface");
        std::ofstream file(filename, std::ios::binary);
        file.write(reinterpret_cast<const char*>(pixels.data()), pixels.size());
        require(bool(file), "could not save the reconstructed UHD I420 frame");
    }

    unsigned size() const { return writes; }
};

"""


def wiring(source):
    return change(source, "\nendmodule", PREDICATES + "\nendmodule")


def driver(source, max_macroblocks):
    source = change(source, "#include <string>\n", "#include <string>\n#include <string_view>\n")
    source = change(source, "bool success, const std::string& message", "bool success, std::string_view message")
    source = change(source, "throw std::runtime_error(message);", "throw std::runtime_error(std::string(message));")
    source = change(source, f"std::array<Expected, {max_macroblocks}>", "std::vector<Expected>")
    source = change(source, "    source.rbsp = bytes(rbsp);",
                    "    source.rbsp = bytes(rbsp);\n"
                    "    unsigned count;\n"
                    "    input >> count;\n"
                    f"    require(bool(input) && count > 0 && count <= {max_macroblocks}, \"invalid native slice count\");\n"
                    "    source.macroblocks.resize(count);")
    source = change(source, "\nclass Replay {", "\n" + SURFACE + "class Replay {")
    source = change(source, "unsigned run(const Source& source, unsigned gap)",
                    "unsigned run(const Source& source, unsigned gap, Surface& surface)")
    source = change(source, "3'000'000 + source.rbsp.size()", "55'000'000 + source.rbsp.size()")
    source = change(source, "initialized && retired < source.macroblocks.size() && !dut.mb_terminate_end,",
                    "initialized && retired < source.macroblocks.size() &&\n"
                    "                        dut.mb_terminate_end == (retired + 1 == source.macroblocks.size()),")
    source = change(source, '"arithmetic state differs at pixel pair retirement");',
                    '"arithmetic state differs at original MB " + std::to_string(source.first_mb + retired - 1));')
    source = change(source, "!dut.done_error && !dut.end_of_slice &&", "!dut.done_error && dut.end_of_slice &&")
    source = change(source, "                            covered[pos] = true;",
                    "                            covered[pos] = true;\n"
                    "                            surface.put(dut.pixels_address, dut.pixels_plane, dut.pixels_x + x,\n"
                    "                                        dut.pixels_y + y, observed);")
    source = change(source, "    require(argc == 3, \"expected native vectors and gap count\");",
                    "    require(argc == 4, \"expected native vectors, gap count, and output surface\");")
    source = change(source, """    Source source;
    unsigned pairs = 0, shortest = std::numeric_limits<unsigned>::max(), longest = 0;""",
                    """    Source source;
    Surface surface;
    unsigned filled = 0, slices = 0;""")
    source = change(source, """            const unsigned cycles = replay.run(source, gap);
            shortest = std::min(shortest, cycles);
            longest = std::max(longest, cycles);""",
                    """            require(source.first_mb == filled, "source slice addresses were not contiguous");
            const unsigned cycles = replay.run(source, gap, surface);
            filled += source.macroblocks.size();
            std::cout << source.first_mb << ' ' << filled - 1 << ' ' << source.macroblocks.size() << ' '
                      << cycles << '\\n' << std::flush;""")
    source = change(source, "        ++pairs;", "        ++slices;")
    source = change(source, f"    std::cout << pairs << ' ' << pairs * {max_macroblocks} << ' ' << pairs * {max_macroblocks * 384}"
                    " << ' ' << shortest << ' ' << longest << '\\n';",
                    "    require(slices == 8 && filled == 32400, \"incomplete eight-slice picture\");\n"
                    "    surface.save(argv[3]);\n"
                    "    std::cout << slices << ' ' << filled << ' ' << surface.size() << '\\n';")
    return source
