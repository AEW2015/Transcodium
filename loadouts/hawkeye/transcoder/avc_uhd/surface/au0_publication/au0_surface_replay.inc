constexpr unsigned strip_height = 256;
constexpr unsigned strip_y_bytes = width * strip_height;
constexpr unsigned strip_c_bytes = strip_y_bytes / 4;
constexpr unsigned strip_bytes = strip_y_bytes + 2 * strip_c_bytes;
constexpr unsigned strip_mbs = mb_columns * strip_height / 16;

struct Block {
    unsigned mb, plane, x, y, side;
    bool last;
};

std::vector<Block> get_blocks(const char* path) {
    std::ifstream modes(path);
    std::vector<Block> blocks;
    unsigned i8_count = 0;
    for (unsigned mb = 0; mb < strip_mbs; ++mb) {
        unsigned i8;
        require(bool(modes >> i8) && i8 < 2, "incomplete original AU0 transform modes");
        i8_count += i8;
        if (i8) {
            for (unsigned chunk = 0; chunk < 4; ++chunk)
                blocks.push_back({mb, 0, (chunk & 1) * 8, (chunk >> 1) * 8, 8, false});
        } else {
            for (unsigned chunk = 0; chunk < 16; ++chunk) {
                const unsigned x = ((chunk & 4) >> 1 | (chunk & 1)) * 4;
                const unsigned y = ((chunk & 8) >> 2 | ((chunk & 2) >> 1)) * 4;
                blocks.push_back({mb, 0, x, y, 4, false});
            }
        }
        for (unsigned plane = 1; plane <= 2; ++plane)
            for (unsigned chunk = 0; chunk < 4; ++chunk)
                blocks.push_back({mb, plane, (chunk & 1) * 4, (chunk >> 1) * 4, 4, plane == 2 && chunk == 3});
    }
    unsigned extra;
    require(!(modes >> extra) && modes.eof() && i8_count == 332, "original VCL1 transform mix differs");
    return blocks;
}

Source read_strip(const char* path) {
    Source raw(strip_bytes);
    std::ifstream input(path, std::ios::binary);
    require(bool(input.read(reinterpret_cast<char*>(raw.data()), raw.size())) &&
            input.peek() == std::char_traits<char>::eof(), "expected one exact original AU0 VCL1 capture");
    return raw;
}

void drive_block(Vavc_uhd_au0_surface& dut, const Source& strip, const Block& block) {
    dut.pixels_address = block.mb;
    dut.pixels_plane = block.plane;
    dut.pixels_x = block.x;
    dut.pixels_y = block.y;
    dut.pixels_size8 = block.side == 8;
    dut.pixels_last = block.last;
    const unsigned stride = block.plane ? width / 2 : width;
    const unsigned plane_start = block.plane ? strip_y_bytes + (block.plane - 1) * strip_c_bytes : 0;
    const unsigned macro_side = block.plane ? 8 : 16;
    const unsigned x = block.mb % mb_columns * macro_side + block.x;
    const unsigned y = block.mb / mb_columns * macro_side + block.y;
    for (unsigned word = 0; word != 16; ++word) dut.pixels[word] = 0;
    for (unsigned row = 0; row < block.side; ++row)
        for (unsigned col = 0; col < block.side; ++col) {
            const unsigned lane = row * block.side + col;
            dut.pixels[lane / 4] |= uint32_t(strip[plane_start + (y + row) * stride + x + col]) << (8 * (lane % 4));
        }
}

enum class Scenario {ready, stalled, duplicate, early_decode_error, late_decode_error, ddr_error};

bool in_strip(unsigned offset) {
    return offset < strip_y_bytes ||
           (offset >= luma_bytes && offset < luma_bytes + strip_c_bytes) ||
           (offset >= luma_bytes + chroma_bytes && offset < luma_bytes + chroma_bytes + strip_c_bytes);
}

void verify(Vavc_uhd_au0_surface& dut, const Source& strip, const Source& stock, const std::vector<Block>& blocks,
            Scenario scenario, const char* label) {
    const bool stalled = scenario != Scenario::ready;
    const bool failure = scenario != Scenario::ready && scenario != Scenario::stalled;
    const bool duplicate = scenario == Scenario::duplicate;
    const bool early = scenario == Scenario::early_decode_error;
    const bool late = scenario == Scenario::late_decode_error;
    const bool ddr = scenario == Scenario::ddr_error;
    const unsigned offered = duplicate ? 6 : early ? 100 : blocks.size();
    dut.start_valid = 1;
    dut.surface_base = base;
    dut.surface_handle = handle;
    dut.done_ready = dut.pixels_valid = dut.decoder_done_valid = dut.pixels_error = dut.bvalid = 0;
    dut.eval();
    require(dut.start_ready, "surface retry was blocked after the preceding report");
    tick(dut);
    dut.start_valid = 0;
    AxiSink sink(stock, stalled, ddr);
    unsigned next = 0, writer_wait = 0, input_stalls = 0;
    bool held = false, status_sent = false;
    for (unsigned cycle = 0; cycle < 2200000; ++cycle) {
        dut.pixels_valid = next < offered && (held || !stalled || cycle % 11 != 2);
        if (dut.pixels_valid) drive_block(dut, strip, blocks[duplicate && next == 1 ? 0 : next]);
        // Hold the final decoder status after the physical writer has drained
        // to distinguish provisional bytes from the slice publication fence.
        const bool defer_status = scenario == Scenario::stalled || late;
        dut.decoder_done_valid = !status_sent && next == offered && (!defer_status || writer_wait >= 37);
        dut.decoder_done_error = early || late;
        dut.decoder_positive_end = !early && !late;
        sink.drive(dut, cycle);
        dut.eval();
        held = dut.pixels_valid && !dut.pixels_ready;
        input_stalls += held;
        if (dut.pixels_valid && dut.pixels_ready) ++next;
        if (dut.writer_done_valid && !status_sent) {
            require(!dut.done_valid, "DDR fence published before accepted decoder completion");
            ++writer_wait;
        }
        if (dut.decoder_done_valid && dut.decoder_done_ready) status_sent = true;
        sink.advance(dut, cycle);
        if (!dut.done_valid) {
            tick(dut);
            continue;
        }
        require(status_sent && next == offered && sink.drained(), "slice completed before input or DDR retirement");
        require(dut.done_error == failure && dut.done_base == base && dut.done_handle == handle,
                "slice completion status or handle changed");
        if (early || duplicate) require(sink.pairs == 0, "invalid first band issued DDR writes");
        else if (ddr) require(sink.pairs > 0 && sink.pairs <= 8, "DDR fault exceeded first outstanding window");
        else {
            require(sink.pairs == strip_bytes / 32, "rectangular slice footprint did not fully retire");
            for (unsigned beat = 0; beat < sink.written.size(); ++beat)
                require(bool(sink.written[beat]) == in_strip(beat * 32), "writer escaped or skipped a plane of VCL1");
        }
        if (defer_status) require(writer_wait >= 37, "decoder hold did not reach the DDR fence");
        dut.pixels_valid = dut.decoder_done_valid = dut.bvalid = 0;
        for (unsigned hold = 0; hold < 4; ++hold) {
            dut.eval();
            require(dut.done_valid && dut.done_error == failure && dut.done_base == base &&
                    dut.done_handle == handle && !dut.start_ready, "held publication changed");
            tick(dut);
        }
        dut.done_ready = 1;
        tick(dut);
        require(!dut.done_valid && dut.start_ready, "publication did not release the slice slot");
        std::cout << label << ' ' << cycle + 1 << ' ' << next << ' ' << sink.pairs << ' ' << sink.replies
                  << ' ' << sink.peak << ' ' << writer_wait << ' ' << input_stalls << ' ' << failure << '\n';
        return;
    }
    throw std::runtime_error(std::string(label) + " surface handoff did not retire");
}
}  // namespace

int main(int argc, const char** argv) try {
    require(argc == 4, "usage: au0_surface LIVE_PPS_STRIP STOCK_AU0 VCL1_TRANSFORM_MODES");
    const auto strip = read_strip(argv[1]);
    const auto stock = read_surface(argv[2]);
    const auto blocks = get_blocks(argv[3]);
    Vavc_uhd_au0_surface dut;
    dut.reset = 1;
    dut.start_valid = dut.pixels_valid = dut.awready = dut.wready = dut.bvalid = dut.done_ready = dut.decoder_done_valid = 0;
    tick(dut);
    dut.reset = 0;
    verify(dut, strip, stock, blocks, Scenario::ready, "ready");
    verify(dut, strip, stock, blocks, Scenario::stalled, "stalled");
    verify(dut, strip, stock, blocks, Scenario::duplicate, "duplicate-block");
    verify(dut, strip, stock, blocks, Scenario::early_decode_error, "early-decode-error");
    verify(dut, strip, stock, blocks, Scenario::late_decode_error, "late-decode-error");
    verify(dut, strip, stock, blocks, Scenario::ddr_error, "ddr-error");
    verify(dut, strip, stock, blocks, Scenario::ready, "same-instance-retry");
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
