"""Generate the eight-slice replay using the sealed serial AU4 and four-lane host fixtures."""

from replay_au4_complete import driver as serial_driver, raster as serial_raster
from replay_au4_packed_reference import HERE, change
from stage_au4_shared_ddr import context_driver, span_raster


BUS = "au4_shared_ddr_bus.inc"
ENTRY = "au4_eight_slice_entry.inc"


def raster(source):
    return span_raster(serial_raster(source))


def intra(source):
    for tag in ("PRIOR_INTRA_CONTEXT", "INTRA", "INTRA_EDGES"):
        source = change(source, f'std::cout << "{tag} "', f'lane_trace() << "{tag} "')
    return source


def driver(source):
    source = context_driver(serial_driver(source))
    source = change(source, """                dut.fetch_response_valid = decision.response;
                dut.eval();""", """                dut.fetch_response_valid = decision.response;
                if (decision.response)
                    for (unsigned word = 0; word < 8; ++word) dut.fetch_response_data[word] = decision.data[word];
                dut.eval();""")
    source = change(source, """            if (dut.fetch_response_valid) {
                const unsigned address = pending.front().address;""", """            if (dut.fetch_response_valid && !active_fabric->uses_shared()) {
                const unsigned address = pending.front().address;""")
    return source + f'\n#include "{ENTRY}"\n'


def bus(source):
    source = change(source, "constexpr unsigned lane_count = 4;", "constexpr unsigned lane_count = 8;")
    source = change(source, "    unsigned offset = 0;\n};", "    unsigned offset = 0;\n    std::array<uint32_t, 8> data{};\n};")
    source = change(source, "    bool shared, ordered;", """    bool shared, ordered;
    const std::array<std::vector<uint8_t>, 2>* references = nullptr;""")
    source = change(source, "    bool commit_memory() {", """    const std::vector<uint8_t>& reference(unsigned handle) const {
        check(references && (handle == handles[0] || handle == handles[1]), "unbound packed reference handle");
        return (*references)[handle == handles[1] ? 1 : 0];
    }

    bool commit_memory() {""")
    source = change(source, "                lane.decision.offset = head.offer.offset;", """                const auto& pixels = reference(head.offer.handle);
                const unsigned base = head.offer.offset;
                check(base + 32 <= pixels.size(), "DDR response escaped its actual reference surface");
                lane.decision.offset = base;
                for (unsigned word = 0; word < 8; ++word)
                    for (unsigned byte = 0; byte < 4; ++byte)
                        lane.decision.data[word] |= uint32_t(pixels[base + 4 * word + byte]) << (8 * byte);""")
    source = change(source, "    bool uses_shared() const { return shared; }", """    void set_references(const std::array<std::vector<uint8_t>, 2>& surfaces) { references = &surfaces; }
    bool uses_shared() const { return shared; }""")
    return change(source, "four-slice model stopped making progress", "eight-slice model stopped making progress")


def write_bus(output, transform=bus):
    path = output / BUS
    path.write_text(transform((HERE / BUS).read_text()))
    return path
